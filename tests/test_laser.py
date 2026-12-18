from __future__ import annotations

import dataclasses
import functools
import gzip
import hashlib
import itertools
import json
import lzma
import pathlib
import struct
import subprocess
import tempfile
import threading
import types
from typing import TYPE_CHECKING

import pytest
from conftest import (
    FASTBOOT_SAID,
    FIT_KEY,
    FitTree,
    fit_image,
    fit_stream,
    pss_sign,
)

from firebreak import cannoli, cannoli_build, laser, probe, route
from firebreak.devices import DEFAULT_BUILDS, LOADER_UNLOCKS, TARGETS
from firebreak.devices import laser as declaration
from firebreak.devices.cannoli import CANNOLI, Backup, LoadRam, Repack
from firebreak.mediatek import bl2, fit
from firebreak.plugin import FastbootFlash, Reboot, Write, ZeroRpmb
from firebreak.states import State
from firebreak.ubi import MOUNT, Volume
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self

ACCESS = b"the access loader, made here"
BUILT = b"the rooted system image, built on the computer"
CHECKS = {"init.firebreak.rc": b"service adbd /sbin/adbd\n"}
GRAPHICS = b"ELF" + b"headless memory graphics" + b" backend"
NAMES = (
    "boot_a",
    "boot_b",
    "system_a",
    "system_b",
    "uboot_a",
    "uboot_b",
    "misc",
    "userdata",
)
# What recovery lists under by-name on a Laser: each partition once by each of the
# two paths, as the one surveyed on 2026-11-26 did.
PARTED = "\n".join(
    f"{name} /dev/block/mmcblk0p{index}" for index, name in enumerate(NAMES, 1)
)
PARTED = PARTED + "\n" + PARTED
PORT = "/dev/ttyACM0"
SERIAL = "TEST1234"
SIZES = {
    "boot_a": 0x1000000,
    "boot_b": 0x1000000,
    "misc": laser.MISC_SIZE,
    "system_a": 0x3E800000,
    "system_b": 0x3E800000,
    "uboot_a": 0x100000,
    "uboot_b": 0x100000,
    "userdata": 0x1000000,
}
STOCK = b"the stock loader" * 40
TWRP = b"the TWRP boot image, made here" * 4


# The Echo as Laser's recovery sees it: what it holds, and what firebreak did to it.
class Echo:
    def __init__(self, serial: str | None = SERIAL) -> None:
        self.adb = ["adb", *(["-s", serial] if serial else [])]
        self.actions: list[object] = []
        self.holds: dict[str, bytes] = {}
        self.made = pathlib.Path("made")
        self.mounts = ""
        self.parts = pathlib.Path("parts")
        self.serial = serial

    def carries(self) -> None:
        self.actions.append("carries")

    def check(self) -> None:
        self.actions.append("check")

    def command(self, *arguments: str, **_options: object) -> bytes:
        self.actions.append(("command", *arguments))
        return b""

    def reboot(self) -> None:
        self.actions.append("reboot")

    def remote_digest(self, volume: Volume, size: int | None = None) -> str:
        data = self.holds.get(volume.name, volume.name.encode())
        return hashlib.sha256(data[:size] if size is not None else data).hexdigest()

    def shell(self, command: str) -> str:
        self.actions.append(("shell", command))
        return self.mounts if command == "cat /proc/mounts" else ""

    def volumes(self) -> dict[str, Volume]:
        self.actions.append("volumes")
        return {
            name: Volume(
                name, f"/dev/block/mmcblk0p{index}", SIZES[name], SIZES[name], 0
            )
            for index, name in enumerate(NAMES, 1)
        }

    def write(
        self, volume: Volume, image: pathlib.Path, files: dict[str, bytes] | None = None
    ) -> None:
        self.actions.append(("write", volume.name, image.name, files))
        self.holds[volume.name] = image.read_bytes()

    # The volumes written, by name, in order.
    def written(self) -> list[str]:
        return [action[1] for action in self.actions if action[:1] == ("write",)]


# The Echo's eMMC and TWRP's /tmp, as Laser's recovery is answered while it writes in
# pieces: what a partition holds, what /tmp holds, and what it was asked. `spoils`
# names pieces, by their ordinal, that arrive otherwise than they were pushed, and
# `fails` names them by where they begin, in MiB, whose `dd` fails.
class Flash:
    def __init__(self, free: int | None = 1 << 30) -> None:
        self.asked: list[object] = []
        self.fails: set[int] = set()
        self.flash: dict[str, bytearray] = {}
        self.free = free
        self.held: dict[str, bytes] = {}
        self.pushes = 0
        self.spoils: set[int] = set()

    def command(self, *arguments: str, **_options: object) -> bytes:
        self.asked.append(arguments)
        if arguments[0] == "push":
            block = pathlib.Path(arguments[1]).read_bytes()
            if self.pushes in self.spoils:
                block = block[:-1] + bytes([block[-1] ^ 0xFF])
            self.pushes += 1
            self.held[arguments[2]] = block
        return b""

    def digest(self, volume: Volume, size: int | None = None) -> str:
        return hashlib.sha256(self.flash[volume.node][:size]).hexdigest()

    def shell(self, command: str) -> str:
        self.asked.append(command)
        piece = laser.REMOTE_PIECE
        if command == "cat /proc/mounts":
            return ""
        if command == "df -Pk /tmp | tail -n 1":
            return (
                "" if self.free is None else f"tmpfs 0 0 {self.free // 1024} 0 /tmp\n"
            )
        if command == f"sha256sum {piece}":
            return f"{hashlib.sha256(self.held[piece]).hexdigest()}  x\n"
        if command == f"rm -f {piece}":
            self.held.clear()
            return ""
        if command == "sync":
            return ""
        head, at, tail = command.partition(f"dd if={piece} of=")
        assert at
        assert head == ""
        node, _, rest = tail.partition(f" bs={laser.MIB} seek=")
        seek = int(rest.removesuffix(" conv=notrunc"))
        if seek in self.fails:
            raise FatalError(message="Recovery command failed: dd: write error")
        block = self.held[piece]
        self.flash[node][seek * laser.MIB : seek * laser.MIB + len(block)] = block
        return ""


# The Echo's preloader window, holding whatever image firebreak started in its RAM.
class Loader:
    def __init__(self) -> None:
        self.actions: list[object] = []
        self.named = False
        self.resident = False

    def flash(self, partition: str, image: bytes) -> None:
        self.actions.append(("flash", partition, image))

    def identify(self) -> None:
        self.actions.append("identify")

    def in_fastboot(self) -> bool:
        return self.resident

    def listed_as_loader(self) -> bool:
        return self.named

    def load(self, data: bytes) -> None:
        self.actions.append(("load", data))

    def rehearse(self, data: bytes) -> None:
        self.actions.append(("rehearse", data))


class Port:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exception: object) -> None:
        return None

    def __init__(self, device: str) -> None:
        self.device = device


class Windows:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, clock: list[float]) -> None:
        self.always: list[str] = []
        self.attempts = 0
        self.clock = clock
        self.failing = 0
        self.uploads: list[tuple[str, bytes]] = []
        self.unopenable_until = -1.0
        self.warnings: list[str] = []
        self.when: Callable[[float], bool] | None = None
        monkeypatch.setattr(laser, "preloader", self.ports)
        monkeypatch.setattr(laser.serial, "Serial", self.open)
        monkeypatch.setattr(bl2, "upload", self.upload)
        monkeypatch.setattr(
            laser, "warn", lambda **said: self.warnings.append(said["text"])
        )

    def open(self, device: str, **_options: object) -> Port:
        self.attempts += 1
        if self.clock[0] < self.unopenable_until:
            said = "busy"
            raise OSError(said)
        return Port(device)

    def ports(self) -> list[str]:
        if self.when is not None:
            return [PORT] if self.when(self.clock[0]) else []
        return list(self.always)

    def upload(self, port: Port, data: bytes, **_options: object) -> None:
        if self.failing:
            self.failing -= 1
            said = "BL2 response mismatch; no further command sent"
            raise FatalError(message=said)
        self.uploads.append((port.device, data))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [0.0]

    def monotonic() -> float:
        now[0] += 0.02
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(laser.time, "monotonic", monotonic)
    monkeypatch.setattr(laser.time, "sleep", sleep)
    return now


# Two loaders that would pass every check of `sealed`, signed under the test's key.
@pytest.fixture
def loaders(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    images = {
        "access": fit_image(b"access payload" * 30, stock=STOCK),
        "uboot_a": fit_image(b"verity payload" * 30, stock=STOCK),
    }
    monkeypatch.setattr(laser, "STOCK_STREAM", fit_stream(images["access"]))
    monkeypatch.setattr(
        laser, "LOADERS", {name: sha(data) for name, data in images.items()}
    )
    monkeypatch.setattr(
        laser.cannoli, "nand", lambda **_: types.SimpleNamespace(key=FIT_KEY)
    )
    return images


# The Echo and its preloader window as fakes, aimed at rooted Fire OS, asked nothing,
# with what the route makes and reads out of the OTA already on the computer.
@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Echo, Loader]:
    echo, loader = Echo(), Loader()
    asked: list[str] = []
    monkeypatch.setattr(laser, "asked", asked, raising=False)
    monkeypatch.setattr(laser, "confirm", lambda *, what, **_: asked.append(what))
    monkeypatch.setattr(laser, "Recovery", lambda _serial=None, **_options: echo)
    monkeypatch.setattr(laser, "Transport", lambda _serial=None: loader)
    monkeypatch.setattr(laser, "usb_serial", lambda: SERIAL)
    monkeypatch.setattr(laser, "cycle", lambda: loader.actions.append("power-cycle"))
    seals: list[tuple[str, str]] = []
    monkeypatch.setattr(laser, "seals", seals, raising=False)
    monkeypatch.setattr(
        laser, "sealed", lambda data, name: seals.append((name, sha(data)))
    )
    made, parts = tmp_path / "made", tmp_path / "parts"
    made.mkdir()
    parts.mkdir()
    for name, data in (("access", ACCESS), ("boot_b", TWRP), ("uboot_a", b"loader")):
        (made / f"{name}.img").write_bytes(data)
    for name in ("boot.img", "system.img", "uboot.img"):
        (parts / name).write_bytes(b"stock " + name.encode())
    echo.made, echo.parts = made, parts
    images = {"boot_a": "boot.img", "system_a": "system.img", "uboot_a": "uboot.img"}
    monkeypatch.setattr(
        laser.cannoli,
        "nand",
        lambda **_: types.SimpleNamespace(
            images=images, key=FIT_KEY, made=made, parts=parts
        ),
    )
    monkeypatch.setattr(laser.cannoli, "made", lambda **_: cannoli.Made(made))
    monkeypatch.setattr(
        laser.cannoli, "extracted", lambda **_: cannoli.Parts(parts, images)
    )
    monkeypatch.setattr(
        laser.cannoli, "loaders_of", lambda _parts, _size: {"access": ACCESS}
    )
    monkeypatch.setattr(laser.cannoli, "save", lambda _images: None)
    monkeypatch.setattr(laser.cannoli, "layers", lambda: ())
    monkeypatch.setattr(laser.cannoli, "rooted_build", lambda _recovery, _given: "8349")
    monkeypatch.setattr(
        laser.cannoli, "back_up", lambda _recovery: echo.actions.append("backed up")
    )
    monkeypatch.setattr(
        laser.cannoli, "wait_recovery", lambda _recovery: echo.actions.append("waited")
    )
    monkeypatch.setattr(laser.fireos, "lock_key", lambda: b"the key")
    release = LOADER_UNLOCKS[declaration.LASER]
    unpacked = {release.files[name].name: tmp_path / name for name in ("adbd", "tools")}
    monkeypatch.setattr(laser, "unpack", lambda *, download: unpacked[download.name])
    repacking(monkeypatch)
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    return echo, loader


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch, clock: list[float]) -> Windows:
    return Windows(monkeypatch, clock)


# Aim the run at one of Laser's targets, as its command does.
def aimed(monkeypatch: pytest.MonkeyPatch, target: object) -> None:
    monkeypatch.setattr(name="target", target=laser.ARGUMENTS, value=target)
    given = (
        DEFAULT_BUILDS[declaration.LASER]
        if getattr(target, "unlock", 1) is None
        else ""
    )
    monkeypatch.setattr(name="build", target=laser.ARGUMENTS, value=given)


# Laser's recovery as a script answers its questions: `listing` under by-name, each
# partition's size in bytes (None where it says nothing) and what is mounted.
def answered(
    monkeypatch: pytest.MonkeyPatch,
    *,
    listing: str = PARTED,
    mounted: str = "",
    sizes: dict[str, int | None] | None = None,
) -> laser.Recovery:
    echo = laser.Recovery(SERIAL)
    given = {
        f"/dev/block/mmcblk0p{index}": {**SIZES, **(sizes or {})}[name]
        for index, name in enumerate(NAMES, 1)
    }

    def shell(command: str, **_options: object) -> str:
        if command == "cat /proc/mounts":
            return mounted
        if command.startswith("for link in"):
            return listing
        if command.startswith("cat /sys/class/block/"):
            size = given.get("/dev/block/" + command.split("/")[4])
            return "" if size is None else str(size // 512)
        pytest.fail(command)

    monkeypatch.setattr(echo, "shell", shell)
    return echo


# A stock boot FIT signed as Laser's is: no signed node covers the ramdisk.
def boot_image() -> bytes:
    tree = FitTree()
    tree.begin("")
    tree.begin("images")
    tree.begin("kernel-1")
    tree.prop("data", b"the stock kernel")
    tree.begin("hash-1")
    tree.prop("algo", b"sha256\0")
    tree.prop("value", hashlib.sha256(b"the stock kernel").digest())
    tree.end()
    tree.end()
    tree.begin("ramdisk-1")
    tree.prop("data", b"the stock ramdisk")
    tree.prop("compression", b"gzip\0")
    tree.begin("hash-1")
    tree.prop("algo", b"sha256\0")
    tree.prop("value", hashlib.sha256(b"the stock ramdisk").digest())
    tree.end()
    tree.end()
    tree.end()
    tree.begin("configurations")
    tree.prop("default", b"laser-mt8512\0")
    tree.begin("conf-1")
    tree.prop("kernel-1", b"kernel-1\0")
    tree.begin("signature-1")
    tree.prop("algo", b"sha256,rsa2048\0")
    tree.prop("key-name-hint", b"fireos-production\0")
    tree.prop(
        "hashed-nodes",
        b"/\0/configurations/conf-1\0/images/kernel-1\0/images/kernel-1/hash-1\0",
    )
    tree.prop("hashed-strings", struct.pack(">II", 0, len(tree.strings)))
    length = FIT_KEY[0].bit_length() // 8
    at = tree.prop("value", bytes(length))
    tree.end()
    tree.end()
    tree.end()
    tree.end()
    image = bytearray(tree.image())
    image[at : at + length] = pss_sign(fit.Fit(image).signed_stream(fit.SIGNATURE))
    return bytes(image)


# A loader release pinned, as Laser's is to be: the unlock's source with a sha256.
def pinned(monkeypatch: pytest.MonkeyPatch, name: str = "fireos6") -> None:
    release = LOADER_UNLOCKS[declaration.LASER]
    unlock = dataclasses.replace(
        release,
        source=dataclasses.replace(release.source, sha256="0" * 64, size=4096),
    )
    monkeypatch.setattr(laser, "LOADER_UNLOCKS", {declaration.LASER: unlock})
    target = TARGETS[declaration.LASER][name]
    aimed(
        monkeypatch,
        target if target.unlock is None else dataclasses.replace(target, unlock=unlock),
    )


def ramdisk() -> bytes:
    def header(inode: int) -> bytes:
        return b"070701" + f"{inode:08x}".encode() + b"0" * 96

    entries = [
        ("init.recovery.mt8512.rc", header(1), b"on init\n"),
        ("init.recovery.usb.rc", header(2), b"on boot\n"),
        ("prop.default", header(3), b"ro.adb.secure=1\n"),
        ("sbin/libminuitwrp.so", header(4), b"ELF, the build's own"),
        ("sbin/permissive.sh", header(5), b"#!/sbin/sh\nsetenforce 0\n"),
        ("TRAILER!!!", header(6), b""),
    ]
    return gzip.compress(cannoli_build.write_cpio(entries), mtime=0)


# What `cannoli.repacked` was asked, as it builds the rooted image.
def repacking(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    def repacked(**options: object) -> tuple[bytes, dict[str, bytes]]:
        calls.append(options)
        return BUILT, CHECKS

    monkeypatch.setattr(laser.cannoli, "repacked", repacked)
    return calls


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_a_boot_control_block_selects_a_slot_and_asks_for_its_recovery_or_not() -> None:
    image = laser.misc_image("b", recovery=True)
    assert len(image) == 0x80000
    assert image[:13] == b"boot-recovery"
    assert image[13:0x360] == bytes(0x360 - 13)
    assert struct.unpack_from("<I", image, 0x360) == (0x42424100,)
    assert image[0x364:0x367] == b"\x01\xbe\xbf"
    assert laser.misc_image("a")[0x364:0x367] == b"\x01\xbf\xbe"
    assert laser.misc_image("a")[:0x360] == bytes(0x360)
    with pytest.raises(FatalError, match="Unknown slot"):
        laser.misc_image("c")


def test_a_failed_upload_waits_for_the_next_window(windows: Windows) -> None:
    windows.failing = 1
    windows.when = lambda now: 0.4 < now < 1.0 or now > 1.5
    laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == [(PORT, b"loader")]
    assert windows.warnings == [
        (
            "That window did not take the loader (BL2 response mismatch; no further"
            " command sent). Power-cycle the Echo to offer another"
        )
    ]


def test_a_fresh_window_is_caught_and_given_one_attempt(windows: Windows) -> None:
    windows.when = lambda now: now > 0.5
    laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == [(PORT, b"loader")]
    assert windows.warnings == []
    assert windows.attempts == 1


@pytest.mark.parametrize(
    ("kept", "goes_on"),
    [
        ("preloader-laser-v1.0.0 0f82f24d1832", True),
        ("preloader-laser-v1.0.0 ", True),
        ("bl2-brownie-v1.0.0 f3fbb360f5f4", False),
    ],
)
def test_a_laser_s_backup_made_under_another_recovery_release_is_gone_on_from(
    kept: str, goes_on: bool, tmp_path: pathlib.Path
) -> None:
    # The first unlock of 2026-12-17 backed the Echo up under the tree's recovery of
    # 2026-12-16, and a rerun under that of 2026-12-17 stopped at it.
    directory = tmp_path / "backup"
    directory.mkdir()
    volumes = {}
    for name in laser.BACKUP:
        data = name.encode()
        (directory / f"{name}.bin").write_bytes(data)
        volumes[name] = {"sha256": sha(data), "size": len(data)}
    report = {
        "bundle": kept,
        "format": 1,
        "product": "laser",
        "serial": SERIAL,
        "volumes": volumes,
    }
    (directory / "backup.json").write_text(json.dumps(report))
    echo = laser.Recovery(SERIAL)
    label = "preloader-laser-v1.0.0 f3fbb360f5f4"
    if goes_on:
        assert echo.backup(directory, {}, label) == report
    else:
        with pytest.raises(FatalError, match="made for another"):
            echo.backup(directory, {}, label)


def test_a_port_that_is_not_openable_yet_is_retried(windows: Windows) -> None:
    windows.unopenable_until = 0.9
    windows.when = lambda now: now > 0.5
    laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == [(PORT, b"loader")]
    assert windows.warnings == []
    assert windows.attempts > 1


def test_a_port_unopenable_beyond_its_grace_is_left_until_it_comes_back(
    windows: Windows,
) -> None:
    windows.unopenable_until = 3.2
    windows.when = lambda now: 0.5 < now < 3.0 or now > 3.5
    laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == [(PORT, b"loader")]
    assert windows.warnings == [f"{PORT} stayed unopenable for 0.9 s: busy"]


def test_a_power_cycle_asks_for_the_disconnect_then_says_when_to_connect(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(laser.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", asked.append)
    laser.cycle()
    assert asked == ["Disconnect the Echo's power, wait 5 s, then press Enter: "]
    assert capsys.readouterr().out.splitlines()[-1] == "Connect the Echo's power now."


def test_a_power_cycle_under_a_spinning_step_asks_on_a_line_of_its_own(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(laser.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(laser.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", asked.append)
    laser.PROGRESS.begin(estimate=5, label="power-cycle")
    assert laser.PROGRESS.ticker is not None
    laser.cycle()
    assert asked == ["Disconnect the Echo's power, wait 5 s, then press Enter: "]
    laser.PROGRESS.end()
    first, second = capsys.readouterr().out.split("\nConnect the Echo's power now.\n")
    assert first.startswith(laser.PROGRESS.line)
    assert "\n" not in first
    assert second.startswith(laser.PROGRESS.line + "\r" + laser.PROGRESS.line)
    assert second.rstrip("\n").endswith("total")
    assert laser.PROGRESS.ticker is None


def test_a_slot_a_whose_boot_image_no_listed_build_names_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    monkeypatch.setattr(laser.cannoli, "layers", lambda: ())
    echo = answered(monkeypatch)
    read: list[tuple[str, int | None]] = []

    def remote_digest(volume: Volume, size: int | None = None) -> str:
        read.append((volume.name, size))
        return "0" * 64

    monkeypatch.setattr(echo, "remote_digest", remote_digest)
    with pytest.raises(FatalError, match="does not know") as stopped:
        laser.cannoli.rooted_build(echo)
    assert read == [("boot_a", declaration.BOOT[declaration.BUILD][0])]
    assert "nothing is written to it" in stopped.value.message
    assert "docs/laser.md" in stopped.value.message
    assert (
        "as the boot image in boot_a says: over its first"
        f" {declaration.BOOT[declaration.BUILD][0]} bytes, sha256 {'0' * 64}. So"
    ) in stopped.value.message


def test_a_slot_a_with_the_listed_build_s_boot_image_is_rooted_where_it_stands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    monkeypatch.setattr(laser.cannoli, "layers", lambda: ())
    asked: list[str] = []
    monkeypatch.setattr(
        laser.cannoli, "confirm", lambda **options: asked.append(options["what"])
    )
    echo = answered(monkeypatch)
    monkeypatch.setattr(
        echo, "remote_digest", lambda *_given: declaration.BOOT[declaration.BUILD][1]
    )
    assert laser.cannoli.rooted_build(echo) == "8349"
    assert asked == [
        (
            "rooted Fire OS 6 8349 is not yet verified on hardware for the Amazon Echo "
            "(4th Generation), so firebreak asks before it writes one"
        )
    ]


def test_a_staged_image_is_a_file_only_while_it_is_written(
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch_dir = tmp_path / "staging"
    monkeypatch_dir.mkdir()
    original = laser.tempfile.mkstemp
    laser.tempfile.mkstemp = lambda **options: original(  # type: ignore[assignment]
        dir=monkeypatch_dir,
        **{key: value for key, value in options.items() if key != "dir"},
    )
    try:
        with laser.staged(b"the block") as path:
            held = (
                path.parent,
                path.name.startswith("firebreak-laser-"),
                path.read_bytes(),
            )
        gone = not path.exists()
    finally:
        laser.tempfile.mkstemp = original  # type: ignore[assignment]
    assert held == (monkeypatch_dir, True, b"the block")
    assert gone


def test_a_step_firebreak_cannot_carry_out_is_refused(rig: tuple[Echo, Loader]) -> None:
    echo, loader = rig
    carrying = laser.Carrying(
        made=cannoli.Made(echo.made),
        parts=cannoli.Parts(echo.parts),
        recovery=echo,
        restart=lambda: None,
        stock=False,
        transport=loader,
    )
    with pytest.raises(FatalError, match="cannot carry out: ZeroRpmb"):
        carrying.perform(ZeroRpmb(expect=b""))  # type: ignore[arg-type]


def test_a_window_that_did_not_take_the_loader_is_not_offered_it_again(
    windows: Windows,
) -> None:
    windows.when = lambda now: now > 0.5
    windows.failing = 1
    with pytest.raises(FatalError, match="No preloader window was caught in 1 s"):
        laser.through_window(b"loader", fresh=False, seconds=1)
    assert windows.uploads == []
    assert windows.attempts == 1


def test_a_write_over_fastboot_that_fails_says_nothing_after_it_was_written(
    rig: tuple[Echo, Loader],
) -> None:
    _, loader = rig

    def flash(partition: str, image: bytes) -> None:
        loader.actions.append(("flash", partition, image))
        said = "Laser fastboot failed; no further writes attempted"
        raise FatalError(message=said)

    loader.flash = flash  # type: ignore[method-assign]
    with pytest.raises(FatalError, match="nothing after it was written"):
        laser.write(loader, "misc", laser.misc_image("b"))
    assert loader.actions == [("flash", "misc", laser.misc_image("b"))]


def test_after_a_reset_a_dead_port_is_left_until_it_comes_back(
    windows: Windows,
) -> None:
    windows.when = lambda now: now < 1.0 or now > 1.5
    laser.through_window(b"loader", fresh=False, seconds=120)
    assert windows.uploads == [(PORT, b"loader")]
    assert windows.warnings == []


def test_an_echo_already_on_is_refused_for_a_fresh_window(windows: Windows) -> None:
    windows.always = [PORT]
    with pytest.raises(FatalError, match="already on"):
        laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == []


def test_an_echo_nowhere_on_usb_is_asked_to_check_its_cable_not_soldered_wires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    said = cannoli.unanswered(ids=frozenset(), last="")
    assert "check the USB cable and try another USB port" in said
    assert "soldered" not in said


def test_an_echo_powered_on_too_early_is_refused(
    windows: Windows, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(laser, "POWER_ON", 10.0)
    windows.when = lambda now: now > 0.5
    with pytest.raises(FatalError, match="powered on before"):
        laser.through_window(b"loader", fresh=True, seconds=120)
    assert windows.uploads == []


def test_an_image_over_the_loader_s_download_limit_is_not_flashed(
    rig: tuple[Echo, Loader],
) -> None:
    echo, loader = rig
    (echo.made / "boot_b.img").write_bytes(bytes(laser.DOWNLOAD_LIMIT + 1))
    carrying = laser.Carrying(
        made=cannoli.Made(echo.made),
        parts=cannoli.Parts(echo.parts),
        recovery=echo,
        restart=lambda: None,
        stock=False,
        transport=loader,
    )
    step = FastbootFlash(image="boot_b", label="write TWRP to slot B", target="boot_b")
    with pytest.raises(FatalError, match="max-download-size"):
        carrying.perform(step)
    assert loader.actions == []


def test_await_loader_polls_fastboot_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = laser.Transport(SERIAL)
    answers = iter([
        "",
        f"{SERIAL}X\tAndroid Fastboot\n",
        ("no permissions (missing udev rules? user is in the plugdev group?)\n"),
        f"other\tdevice\n{SERIAL}\tfastboot\n",
    ])
    monkeypatch.setattr(laser, "fastboot_devices", lambda: next(answers, ""))
    monkeypatch.setattr(laser.time, "monotonic", itertools.count(0, 3).__next__)
    monkeypatch.setattr(laser.time, "sleep", lambda _seconds: None)
    transport.await_loader()
    with pytest.raises(FatalError, match="did not appear"):
        transport.await_loader()


def test_carrying_carries_out_each_kind_of_step_the_plan_holds(
    capsys: pytest.CaptureFixture[str],
    rig: tuple[Echo, Loader],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo, loader = rig
    calls = repacking(monkeypatch)
    carrying = laser.Carrying(
        daemon=pathlib.Path("adbd"),
        key=b"the key",
        made=cannoli.Made(echo.made),
        parts=cannoli.Parts(echo.parts),
        recovery=echo,
        restart=lambda: loader.actions.append("restarted"),
        stock=False,
        tools=pathlib.Path("tools"),
        transport=loader,
    )
    carrying.perform(LoadRam(image="access", product="laser"))
    assert loader.actions == [("load", ACCESS)]
    assert laser.seals == [("access", sha(ACCESS))]
    carrying.perform(FastbootFlash(image="boot_b", label="write TWRP", target="boot_b"))
    carrying.perform(FastbootFlash(image="misc", label="select B", target="misc"))
    assert loader.actions[1:] == [
        ("flash", "boot_b", TWRP),
        ("flash", "misc", laser.misc_image("b", recovery=True)),
    ]
    said = capsys.readouterr().out.splitlines()
    assert [line for line in said if line.startswith("✅")] == [
        "✅ TWRP is in slot B's boot image",
        "✅ Slot B is selected, and its recovery asked for",
    ]
    carrying.perform(Reboot(label="restart"))
    carrying.perform(Backup())
    assert loader.actions[-1] == "restarted"
    assert echo.actions == ["backed up"]
    carrying.perform(Repack())
    assert calls == [
        {
            "daemon": pathlib.Path("adbd"),
            "key": b"the key",
            "overlays": (),
            "parts": cannoli.Parts(echo.parts),
            "recovery": echo,
            "tools": pathlib.Path("tools"),
        }
    ]
    assert (echo.made / "system_a.img").read_bytes() == BUILT
    assert carrying.checks == CHECKS
    assert "build the rooted system image" in laser.PROGRESS.line
    with pytest.raises(FatalError, match="repacks with no tools"):
        dataclasses.replace(carrying, daemon=None, tools=None).perform(Repack())


def test_carrying_takes_each_image_from_where_the_plan_says(
    capsys: pytest.CaptureFixture[str],
    rig: tuple[Echo, Loader],
) -> None:
    echo, _ = rig
    built = echo.made / "system_a.img"
    built.write_bytes(BUILT)
    carrying = laser.Carrying(
        checks=CHECKS,
        image=built,
        made=cannoli.Made(echo.made),
        parts=cannoli.Parts(echo.parts),
        recovery=echo,
        restart=lambda: None,
        stock=True,
        transport=Loader(),
    )
    carrying.write(image="boot_a", label="write slot A's boot", target="boot_a")
    carrying.write(image="system_b", label="write stock to slot B", target="system_b")
    carrying.write(image="misc", label="select slot A", target="misc")
    carrying.write(image="system_a", label="write the rooted system", target="system_a")
    dataclasses.replace(carrying, stock=False).write(
        image="uboot_a", label="write slot A's bootloader", target="uboot_a"
    )
    dataclasses.replace(carrying, image=None).write(
        image="system_a", label="write a made system", target="system_a"
    )
    assert echo.written() == [
        "boot_a",
        "system_b",
        "misc",
        "system_a",
        "uboot_a",
        "system_a",
    ]
    writes = [action for action in echo.actions if action[:1] == ("write",)]
    assert [action[2] for action in writes] == [
        "boot.img",
        "system.img",
        writes[2][2],
        "system_a.img",
        "uboot_a.img",
        "system.img",
    ]
    assert writes[2][2].startswith("firebreak-laser-")
    assert echo.holds["misc"] == laser.misc_image("a")
    assert [action[3] for action in writes] == [None, None, None, CHECKS, None, None]
    assert laser.seals == [("uboot_a", sha(b"loader"))]
    assert [
        line for line in capsys.readouterr().out.splitlines() if line.startswith("✅")
    ] == [
        "✅ Write slot A's boot, read back and verified",
        "✅ Write stock to slot B, read back and verified",
        "✅ Select slot A, read back and verified",
        "✅ Write the rooted system, read back and verified",
        "✅ Write slot A's bootloader, read back and verified",
        "✅ Write a made system, read back and verified",
    ]


def test_every_loader_echo_is_shipped_the_same_adb_daemon_and_policy_tool() -> None:
    for device, unlock in LOADER_UNLOCKS.items():
        first = "" if device is CANNOLI else device.name + "-"
        assert unlock.files["adbd"].name == first + "adbd-8c38b2eb.zip"
        assert unlock.files["tools"].name == device.name + "-tools-0ff82b74.zip"


def test_fastboot_devices_failure_is_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_arguments: object, **_options: object) -> subprocess.CompletedProcess:
        said = "no fastboot"
        raise OSError(said)

    monkeypatch.setattr(laser.subprocess, "run", boom)
    with pytest.raises(FatalError, match="did not answer"):
        laser.fastboot_devices()


def test_fastboot_goes_on_past_what_the_loader_cannot_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(SERIAL)
    said = FASTBOOT_SAID["37.0.3 took it"][1]

    def done(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(arguments, 0, stdout=said)

    monkeypatch.setattr(laser.subprocess, "run", done)
    transport.flash("misc", b"x")


@pytest.mark.parametrize("serial", [None, SERIAL])
def test_fastboot_names_a_serial_only_when_one_is_given(
    monkeypatch: pytest.MonkeyPatch, serial: str | None
) -> None:
    transport = laser.Transport(serial)
    transport.serial = SERIAL
    asked: list[list[str]] = []

    def done(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        asked.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, stdout=b"OKAY\n")

    monkeypatch.setattr(laser.subprocess, "run", done)
    assert transport.fastboot("getvar", "product", timeout=20).strip() == "OKAY"
    transport.reboot()
    assert asked == [
        ["fastboot", *(["-s", serial] if serial else []), "getvar", "product"],
        ["fastboot", *(["-s", serial] if serial else []), "reboot"],
    ]


def test_fastboot_reports_what_went_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = laser.Transport(SERIAL)
    asked: list[tuple[list[str], dict[str, object]]] = []

    def done(arguments: list[str], **options: object) -> subprocess.CompletedProcess:
        asked.append((arguments, options))
        return subprocess.CompletedProcess(
            arguments, 0, stdout=b"(bootloader) product: laser \nOKAY\n"
        )

    monkeypatch.setattr(laser.subprocess, "run", done)
    said = transport.fastboot("getvar", "product", timeout=20)
    assert said == "(bootloader) product: laser \nOKAY\n"
    assert asked == [
        (
            ["fastboot", "-s", SERIAL, "getvar", "product"],
            {
                "check": True,
                "stderr": subprocess.STDOUT,
                "stdout": subprocess.PIPE,
                "timeout": 20,
            },
        )
    ]
    assert transport.variable("product") == "laser"

    def refused(
        arguments: list[str], **_options: object
    ) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            arguments, 0, stdout=b"FAILED (remote: not allowed)"
        )

    monkeypatch.setattr(laser.subprocess, "run", refused)
    with pytest.raises(FatalError, match="reported failure"):
        transport.fastboot("getvar", "product")

    def quiet(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(arguments, 0, stdout=b"OKAY\n")

    monkeypatch.setattr(laser.subprocess, "run", quiet)
    with pytest.raises(FatalError, match="incomplete"):
        transport.variable("product")

    def failed(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        output = b"fastboot: error: " + b"y" * 600
        raise subprocess.CalledProcessError(1, arguments, output=output)

    monkeypatch.setattr(laser.subprocess, "run", failed)
    with pytest.raises(FatalError, match="no further writes attempted") as stopped:
        transport.fastboot("flash", "misc", "x")
    assert "fastboot: error" not in stopped.value.message
    assert len(stopped.value.message) < 600

    for error in (subprocess.TimeoutExpired("fastboot", 60), OSError("gone")):

        def died(
            _arguments: list[str], _error: Exception = error, **_options: object
        ) -> subprocess.CompletedProcess:
            raise _error

        monkeypatch.setattr(laser.subprocess, "run", died)
        with pytest.raises(FatalError, match=r"no further writes attempted$"):
            transport.fastboot("reboot")


@pytest.mark.parametrize(
    "partition",
    [
        "uboot_a",
        "boot_a",
        "system_a",
        "system_b",
        "uboot_b",
        "recovery",
        "lk",
        "tee1",
        "miscx",
    ],
)
def test_flash_refuses_partitions_outside_what_the_route_may_write_over_fastboot(
    monkeypatch: pytest.MonkeyPatch, partition: str
) -> None:
    transport = laser.Transport(SERIAL)
    asked: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        transport, "fastboot", lambda *arguments, **_options: asked.append(arguments)
    )
    with pytest.raises(FatalError, match="never writes"):
        transport.flash(partition, b"x")
    assert asked == []


def test_flash_writes_through_a_file_that_is_gone_afterwards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    transport = laser.Transport(SERIAL)
    asked: list[tuple[tuple[str, ...], dict[str, object], bool]] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def fastboot(*arguments: str, **options: object) -> str:
        asked.append((arguments, options, pathlib.Path(arguments[2]).exists()))
        return "Sending... OKAY"

    monkeypatch.setattr(transport, "fastboot", fastboot)
    transport.flash("misc", laser.misc_image("b"))
    [(arguments, options, there)] = asked
    assert arguments[:2] == ("flash", "misc")
    assert options == {"timeout": 1800}
    assert there
    assert not pathlib.Path(arguments[2]).exists()
    monkeypatch.setattr(transport, "fastboot", lambda *_a, **_k: "")
    with pytest.raises(FatalError, match="did not confirm"):
        transport.flash("misc", b"x")


@pytest.mark.parametrize(
    ("answers", "said"),
    [
        ({}, None),
        ({"product": "cannoli"}, "Unexpected RAM loader"),
        ({"serialno": "OTHER"}, "serial differs"),
        ({"partition-size:uboot_b": "0x1000"}, "partition size"),
        ({"max-download-size": "0x8000000"}, "max-download-size"),
        ({"max-download-size": "lots"}, "max-download-size"),
    ],
)
def test_identify_checks_identity_and_geometry(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, str], said: str | None
) -> None:
    transport = laser.Transport(SERIAL)
    geometry = {
        "max-download-size": "0x01e00000",
        "product": "laser",
        "serialno": SERIAL,
        **{
            "partition-size:" + name: hex(size)
            for name, size in laser.PARTITIONS.items()
        },
        **answers,
    }
    monkeypatch.setattr(transport, "variable", geometry.__getitem__, raising=False)
    if said is None:
        transport.identify()
    else:
        with pytest.raises(FatalError, match=said):
            transport.identify()


def test_identify_teaches_the_serial_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(None)
    geometry = {
        "max-download-size": hex(laser.DOWNLOAD_LIMIT),
        "product": "laser",
        "serialno": "TEST5678",
        **{
            "partition-size:" + name: hex(size)
            for name, size in laser.PARTITIONS.items()
        },
    }
    monkeypatch.setattr(transport, "variable", geometry.__getitem__, raising=False)
    transport.identify()
    assert transport.serial == "TEST5678"
    geometry["serialno"] = "not a serial!"
    with pytest.raises(FatalError, match="gave no USB serial"):
        transport.identify()
    geometry["serialno"] = "ANOTHER-ECHO"
    with pytest.raises(FatalError, match="Fastboot serial differs"):
        transport.identify()
    assert transport.serial == "TEST5678"


def test_in_fastboot_before_the_loader_gave_a_serial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(None)
    answers = iter([
        "",
        ("no permissions (missing udev rules? user is in the plugdev group?)\n"),
        "other\tAndroid Fastboot\n",
        f"{SERIAL}\tAndroid Fastboot\n",
        "other\tAndroid Fastboot\n",
    ])
    monkeypatch.setattr(laser, "fastboot_devices", lambda: next(answers, ""))
    assert transport.in_fastboot() is False
    assert transport.in_fastboot() is False
    assert transport.in_fastboot() is True
    transport.serial = SERIAL
    assert transport.in_fastboot() is True
    assert transport.in_fastboot() is False


def test_in_fastboot_recognises_the_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    # what `fastboot devices` printed on 2026-11-26, the access loader in RAM: the
    # serial, a tab, a space and the USB interface's name; a stock fastboot is listed
    # as "fastboot".  The serial is what the route looks for
    loader = SERIAL + "\t Android Fastboot\n"
    stock = SERIAL + "\tfastboot\n"
    not_listed = [
        "",
        ("no permissions (missing udev rules? user is in the plugdev group?)\n"),
        "other\tAndroid Fastboot\n",
        SERIAL + "X\tAndroid Fastboot\n",
        "other fastboot\n",
    ]
    answers = iter([*not_listed, loader, "", stock])
    monkeypatch.setattr(laser, "fastboot_devices", lambda: next(answers, ""))
    transport = laser.Transport(SERIAL)
    for _ in not_listed:
        assert transport.in_fastboot() is False
    assert transport.in_fastboot() is True
    assert transport.in_fastboot() is False
    assert transport.in_fastboot() is True


def test_laser_s_release_is_pinned_under_the_names_its_tree_gives() -> None:
    unlock = LOADER_UNLOCKS[declaration.LASER]
    for download in (unlock.source, *unlock.files.values()):
        assert len(download.sha256) == 64
        assert set(download.sha256) <= set("0123456789abcdef")
        assert download.size > 0
        assert download.url.endswith("/" + download.name)
        assert download.directory == download.name.removesuffix(".zip")
    assert unlock.source.name == "twrp-laser-3.7.0_9-0-2026-12-18.zip"


def test_laser_s_tables_say_what_the_route_needs_of_it() -> None:
    table = declaration.NAND
    assert table.ext4
    assert table.recipes == {"access": "access", "uboot_a": "verity"}
    assert table.boot_limit == 0xC00000
    assert table.mounts == (
        b"/ ext4 ro wait,recoveryonly,verify",
        b"/ ext4 ro wait,recoveryonly",
    )
    assert table.rules.endswith(b"permissive shell\n")
    assert table.recovery_config == b"laser-mt8512-recovery\0"
    assert table.stock == {
        "boot_a": declaration.BOOT[declaration.BUILD],
        "system_a": declaration.ROOTFS[declaration.BUILD],
        "uboot_a": (753664, table.stock["uboot_a"][1]),
    }
    assert len(table.stock["uboot_a"][1]) == 64
    assert table.limits == declaration.LIMITS
    assert table.system_limit == table.limits["system_a"]
    assert (table.fstab, table.ramdisk_rc, table.product) == (
        "fstab.mt8512",
        None,
        "laser",
    )
    assert table.ring
    assert table.bootloader == table.order == ()
    assert table.prerequisites == table.rollback == {}
    assert table.load == b""
    assert table.images == {
        "boot_a": "boot.img",
        "system_a": "system.img",
        "uboot_a": "uboot.img",
    }
    assert table.boot == declaration.BOOT
    assert len(declaration.BOOT) == 1


def test_load_prompts_then_catches_a_fresh_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(SERIAL)
    order: list[object] = []
    monkeypatch.setattr(
        laser, "power_prompt", functools.partial(order.append, "prompt")
    )
    monkeypatch.setattr(
        transport, "await_loader", functools.partial(order.append, "loader")
    )
    monkeypatch.setattr(
        transport, "identify", functools.partial(order.append, "identify")
    )

    def catch(data: bytes, **options: object) -> None:
        order.append(("catch", data, options))

    monkeypatch.setattr(laser, "through_window", catch)
    transport.load(b"loader")
    assert order == [
        "prompt",
        ("catch", b"loader", {"fresh": True, "seconds": 120, "trace": None}),
        "loader",
        "identify",
    ]


def test_power_prompt_needs_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laser.sys.stdin, "isatty", lambda: False)
    with pytest.raises(FatalError, match="terminal"):
        laser.power_prompt()
    asked: list[str] = []
    monkeypatch.setattr(laser.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", asked.append)
    laser.power_prompt()
    assert asked == ["Disconnect the Echo's power, wait 5 s, then press Enter: "]


def test_preloader_lists_only_the_download_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ports = [
        types.SimpleNamespace(device="/dev/ttyACM1", pid=0x02C0, vid=0x1949),
        types.SimpleNamespace(device="/dev/ttyACM0", pid=0x2000, vid=0x0E8D),
        types.SimpleNamespace(device="/dev/cu.mi0", pid=0x2000, vid=0x0E8D),
    ]
    monkeypatch.setattr(laser.serial.tools.list_ports, "comports", lambda: ports)
    monkeypatch.setattr(laser.sys, "platform", "linux")
    assert laser.preloader() == ["/dev/cu.mi0", "/dev/ttyACM0"]
    monkeypatch.setattr(laser.sys, "platform", "darwin")
    assert laser.preloader() == ["/dev/cu.mi0"]


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("fastboot", 60), OSError()]
)
def test_reboot_ignores_a_hanging_fastboot(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    transport = laser.Transport(SERIAL)
    asked: list[list[str]] = []

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        asked.append(arguments)
        raise error

    monkeypatch.setattr(laser.subprocess, "run", run)
    transport.reboot()
    assert asked == [["fastboot", "-s", SERIAL, "reboot"]]


def test_recovery_names_each_partition_by_its_emmc_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    volumes = answered(monkeypatch).volumes()
    assert volumes["boot_a"] == Volume(
        "boot_a", "/dev/block/mmcblk0p1", 0x1000000, 0x1000000, 0
    )
    assert volumes["misc"] == Volume(
        "misc", "/dev/block/mmcblk0p7", laser.MISC_SIZE, laser.MISC_SIZE, 0
    )
    assert set(volumes) == set(NAMES)


def test_recovery_names_nothing_mounted_over_a_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    volume = Volume("system_a", "/dev/block/mmcblk0p3", 1, 1, 0)
    for mounted in (
        "/dev/block/mmcblk0p3 /mnt x ext4 ro 0 0\n",
        "/dev/block/platform/11230000.mmc/by-name/system_a /mnt x ext4 ro 0 0\n",
    ):
        echo = answered(monkeypatch, mounted=mounted)
        with pytest.raises(FatalError, match="A target partition is mounted: system_a"):
            echo.unmounted({"system_a": volume})
    other = answered(monkeypatch, mounted="/dev/block/mmcblk0p4 /mnt x ext4 ro 0 0\n")
    other.unmounted({"system_a": volume})


def test_recovery_probes_this_computer_s_adb_with_1_kib_holding_0x1a_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = laser.Recovery(SERIAL)
    asked: list[object] = []
    held: list[bytes] = []

    def stream(**options: object) -> subprocess.CompletedProcess[str]:
        asked.append(options)
        held.append(pathlib.Path(options["pieces"][0]).read_bytes())
        return subprocess.CompletedProcess(options["arguments"], 0, stdout="")

    def shell(command: str) -> str:
        asked.append(command)
        return f"{laser.PROBE_BYTES}\n{hashlib.sha256(held[0]).hexdigest()}  x\n"

    monkeypatch.setattr(laser, "stream", stream)
    monkeypatch.setattr(echo, "shell", shell)
    echo.carries()
    echo.carries()
    sent = asked[0]
    assert isinstance(sent, dict)
    assert sent["arguments"] == ["adb", "-s", SERIAL, "shell", "cat > " + laser.PROBE]
    assert sent["timeout"] == laser.PROBE_SECONDS
    assert len(held[0]) == laser.PROBE_BYTES
    assert held[0][:16] == b"\x1a" * 16
    assert not pathlib.Path(sent["pieces"][0]).exists()
    assert asked[1:] == [
        f"wc -c < {laser.PROBE}; sha256sum {laser.PROBE}; rm -f {laser.PROBE}"
    ]
    assert laser.SESSION.carries is True


def test_recovery_reads_the_written_files_through_its_kernel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = laser.Recovery(SERIAL)
    said: list[str] = []
    monkeypatch.setattr(echo, "shell", lambda command, **_options: said.append(command))
    files = {"init.firebreak.rc": b"service adbd /sbin/adbd\n", "sbin/adbd": b"adbd"}
    monkeypatch.setattr(
        echo,
        "command",
        lambda *arguments, **_options: files[
            arguments[1].removeprefix("cat " + MOUNT + "/")
        ],
    )
    volume = Volume("system_a", "/dev/block/mmcblk0p3", 1, 1, 0)
    echo.readable(volume, files)
    assert said == [
        f"mkdir -p {MOUNT}; mount -o ro {volume.node} {MOUNT}",
        f"umount {MOUNT} 2>/dev/null || true; sync",
    ]
    monkeypatch.setattr(echo, "command", lambda *_arguments, **_options: b"otherwise")
    with pytest.raises(FatalError, match=r"kernel reads init\.firebreak\.rc otherwise"):
        echo.readable(volume, {"init.firebreak.rc": b"service adbd /sbin/adbd\n"})
    assert said[-1] == f"umount {MOUNT} 2>/dev/null || true; sync"


def test_recovery_reboots_the_echo_and_tolerates_a_connection_that_drops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = laser.Recovery(SERIAL)
    asked: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        echo, "command", lambda *arguments, **_options: asked.append(arguments)
    )
    echo.reboot()
    assert asked == [("reboot",)]

    def gone(*_arguments: object, **_options: object) -> bytes:
        said = "dropped"
        raise OSError(said)

    monkeypatch.setattr(echo, "command", gone)
    echo.reboot()


@pytest.mark.parametrize(
    ("listing", "sizes", "said"),
    [
        ("boot_a /dev/block/mmcblk0p1\nlk /dev/block/sda1\n", {}, "no eMMC partition"),
        (
            "boot_a /dev/block/mmcblk0p1\nboot_a /dev/block/mmcblk0p2\n",
            {},
            "two partitions",
        ),
        (PARTED, {"boot_a": None}, "gave no size for boot_a"),
        ("boot_b /dev/block/mmcblk0p1\n", {}, "names no boot_a partition"),
        (PARTED, {"boot_a": 0x1000}, "Unexpected Laser partition size: boot_a"),
        (PARTED.replace("misc ", "miscx "), {}, "names no misc partition"),
        (PARTED, {"misc": 0x368 - 512}, "names no misc partition"),
        (PARTED, {"misc": laser.MISC_SIZE + 512}, "names no misc partition"),
    ],
)
def test_recovery_refuses_a_partition_table_that_is_not_the_surveyed_one(
    monkeypatch: pytest.MonkeyPatch,
    listing: str,
    sizes: dict[str, int | None],
    said: str,
) -> None:
    echo = answered(monkeypatch, listing=listing, sizes=sizes)
    with pytest.raises(FatalError, match=said):
        echo.volumes()


def test_recovery_stops_a_pushed_write_where_a_piece_is_spoiled_or_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setattr(laser, "PIECE", 3 << 20)
    laser.SESSION.carries = False
    image = tmp_path / "boot.img"
    image.write_bytes(b"boot" * (10 * laser.MIB // 4))
    volume = Volume("boot_a", "/dev/block/mmcblk0p1", 0x1000000, 0x1000000, 0)
    for spoiled, refused, written, told in (
        ({1}, set(), 1, "ADB staging checksum mismatch"),
        (set(), {6}, 2, "Recovery command failed: dd: write error"),
    ):
        flash = Flash()
        flash.spoils, flash.fails = spoiled, refused
        flash.flash[volume.node] = bytearray(b"\xff" * volume.capacity)
        echo = laser.Recovery(SERIAL)
        monkeypatch.setattr(echo, "shell", flash.shell)
        monkeypatch.setattr(echo, "command", flash.command)
        with pytest.raises(FatalError) as stopped:
            echo.pushed(volume, image)
        at = written * 3 << 20
        assert stopped.value.message == (
            f"Writing boot_a failed in its piece at byte {at}; do not reboot: {told}"
        )
        held = flash.flash[volume.node]
        assert held[:at] == image.read_bytes()[:at]
        assert set(held[at:]) == {0xFF}
        assert flash.held == {}
        assert flash.asked[-1] == f"rm -f {laser.REMOTE_PIECE}"


def test_recovery_stops_when_the_stream_or_the_readback_is_not_what_was_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    laser.SESSION.carries = True
    image = tmp_path / "boot.img"
    image.write_bytes(b"boot" * 100)
    echo = answered(monkeypatch)
    volume = echo.volumes()["boot_a"]
    asked: list[object] = []
    said = "FIREBREAK-DD:0\n"

    def stream(**options: object) -> subprocess.CompletedProcess[str]:
        asked.append(options)
        return subprocess.CompletedProcess(options["arguments"], 0, stdout=said)

    monkeypatch.setattr(laser, "stream", stream)
    monkeypatch.setattr(echo, "remote_digest", lambda *_: laser.digest(image))
    too_big = tmp_path / "big.img"
    too_big.write_bytes(bytes(0x1000000 + 1))
    with pytest.raises(FatalError, match="Image exceeds its partition: boot_a"):
        echo.write(volume, too_big)
    assert asked == []
    said = "FIREBREAK-DD:1\n"
    with pytest.raises(
        FatalError, match="Writing boot_a failed; do not reboot"
    ) as stopped:
        echo.write(volume, image)
    assert "FIREBREAK-DD:1" in stopped.value.message
    said = "FIREBREAK-XX:0\n"
    with pytest.raises(FatalError, match="Writing boot_a failed; do not reboot"):
        echo.write(volume, image)
    said = "FIREBREAK-DD:0\n"
    monkeypatch.setattr(echo, "remote_digest", lambda *_: "0" * 64)
    with pytest.raises(FatalError, match="Readback mismatch: boot_a"):
        echo.write(volume, image)
    monkeypatch.setattr(echo, "remote_digest", lambda *_: laser.digest(image))
    mounted = answered(monkeypatch, mounted=f"{volume.node} /mnt x ext4 ro 0 0\n")
    echo.shell = mounted.shell
    with pytest.raises(FatalError, match="A target partition is mounted: boot_a"):
        echo.write(volume, image)


@pytest.mark.parametrize(("status", "times_out"), [(1, False), (0, True)])
def test_recovery_stops_where_the_adb_carries_no_probe(
    monkeypatch: pytest.MonkeyPatch, status: int, times_out: bool
) -> None:
    echo = laser.Recovery(SERIAL)
    asked: list[object] = []

    def stream(**options: object) -> subprocess.CompletedProcess[str]:
        asked.append(options["arguments"])
        if times_out:
            raise subprocess.TimeoutExpired(options["arguments"], laser.PROBE_SECONDS)
        return subprocess.CompletedProcess(options["arguments"], status, stdout="")

    monkeypatch.setattr(laser, "stream", stream)
    monkeypatch.setattr(echo, "shell", lambda command: asked.append(command) or "")
    with pytest.raises(
        FatalError, match=r"did not carry a 1 KiB probe.*nothing is written"
    ):
        echo.carries()
    assert asked[0] == ["adb", "-s", SERIAL, "shell", "cat > " + laser.PROBE]
    assert len(asked) == 1
    assert laser.SESSION.carries is None


def test_recovery_streams_an_image_to_its_partition_and_reads_it_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    laser.SESSION.carries = True
    image = tmp_path / "system.img"
    image.write_bytes(b"the rooted system image" * 1000)
    echo = answered(monkeypatch)
    volume = echo.volumes()["system_a"]
    asked: list[object] = []

    def stream(**options: object) -> subprocess.CompletedProcess[str]:
        asked.append(options)
        return subprocess.CompletedProcess(
            options["arguments"], 0, stdout="ignored\nFIREBREAK-DD:0\n"
        )

    monkeypatch.setattr(laser, "stream", stream)
    monkeypatch.setattr(
        echo,
        "remote_digest",
        lambda volume_, size: (
            asked.append(("digest", volume_.name, size)) or laser.digest(image)
        ),
    )
    echo.write(volume, image)
    assert asked == [
        {
            "arguments": [
                "adb",
                "-s",
                SERIAL,
                "shell",
                (
                    "dd of=/dev/block/mmcblk0p3 bs=1048576 2>/dev/null;"
                    " echo FIREBREAK-DD:$?; sync"
                ),
            ],
            "pieces": [image],
            "timeout": laser.WRITE_SECONDS,
        },
        ("digest", "system_a", image.stat().st_size),
    ]
    reads: list[dict[str, bytes]] = []
    monkeypatch.setattr(echo, "readable", lambda _volume, files: reads.append(files))
    echo.write(volume, image, files=CHECKS)
    assert reads == [CHECKS]


def test_recovery_takes_a_cutting_adb_as_one_to_push_by_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = laser.Recovery(SERIAL)
    said: list[str] = []
    monkeypatch.setattr(laser, "say", lambda **words: said.append(words["text"]))
    monkeypatch.setattr(
        laser,
        "stream",
        lambda **_options: subprocess.CompletedProcess([], 0, stdout=""),
    )
    monkeypatch.setattr(
        echo,
        "shell",
        lambda _command: f"0\n{hashlib.sha256(b'').hexdigest()}  x\n",
    )
    echo.carries()
    echo.carries()
    assert said == [laser.CUT]
    assert laser.SESSION.carries is False


def test_recovery_writes_an_image_in_pushed_pieces_where_the_adb_cuts_its_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setattr(laser, "PIECE", 3 << 20)
    laser.SESSION.carries = False
    flash = Flash()
    echo = laser.Recovery(SERIAL)
    monkeypatch.setattr(echo, "shell", flash.shell)
    monkeypatch.setattr(echo, "command", flash.command)
    monkeypatch.setattr(echo, "remote_digest", flash.digest)
    monkeypatch.setattr(laser, "stream", lambda **_options: pytest.fail("streamed"))
    image = tmp_path / "boot.img"
    image.write_bytes((bytes(range(256)) * 30000)[: 7 * laser.MIB + 12345])
    volume = Volume("boot_a", "/dev/block/mmcblk0p1", 0x1000000, 0x1000000, 0)
    flash.flash[volume.node] = bytearray(b"\xff" * volume.capacity)
    echo.write(volume, image)
    size = image.stat().st_size
    assert flash.flash[volume.node][:size] == image.read_bytes()
    assert set(flash.flash[volume.node][size:]) == {0xFF}
    assert flash.held == {}
    asked = flash.asked
    pushes = [each for each in asked if isinstance(each, tuple)]
    assert [each[2] for each in pushes] == [laser.REMOTE_PIECE] * 3
    assert not any(pathlib.Path(each[1]).exists() for each in pushes)
    assert asked[1] == "df -Pk /tmp | tail -n 1"
    assert [each for each in asked if str(each).startswith("dd if=")] == [
        f"dd if={laser.REMOTE_PIECE} of={volume.node} bs={laser.MIB} seek={seek}"
        " conv=notrunc"
        for seek in (0, 3, 6)
    ]
    assert asked[-2:] == [f"rm -f {laser.REMOTE_PIECE}", "sync"]


@pytest.mark.parametrize(
    ("free", "megabytes", "pieces"),
    [
        (100 << 20, 60, [0, 50]),
        (20 << 20, 25, [0, 10, 20]),
        (9 << 20, None, "TWRP has 9 MiB free under /tmp"),
        (None, None, "Recovery gave no free space under /tmp"),
    ],
)
def test_recovery_writes_in_pieces_sized_to_the_room_under_tmp_or_stops(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    free: int | None,
    megabytes: int | None,
    pieces: list[int] | str,
) -> None:
    laser.SESSION.carries = False
    flash = Flash(free)
    echo = laser.Recovery(SERIAL)
    monkeypatch.setattr(echo, "shell", flash.shell)
    monkeypatch.setattr(echo, "command", flash.command)
    monkeypatch.setattr(echo, "remote_digest", flash.digest)
    volume = Volume("system_a", "/dev/block/mmcblk0p3", 0x3E800000, 0x3E800000, 0)
    image = tmp_path / "system.img"
    image.write_bytes(bytes((megabytes or 1) << 20))
    flash.flash[volume.node] = bytearray(b"\xff" * ((megabytes or 1) << 20))
    if megabytes is None:
        with pytest.raises(FatalError, match=pieces):
            echo.pushed(volume, image)
        assert flash.pushes == 0
        return
    echo.write(volume, image)
    assert [
        int(str(each).rsplit("seek=", 1)[1].split()[0])
        for each in flash.asked
        if str(each).startswith("dd if=")
    ] == pieces
    assert flash.flash[volume.node] == image.read_bytes()
    assert flash.held == {}


def test_rehearse_catches_before_it_reboots(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = laser.Transport(SERIAL)
    order: list[object] = []
    monkeypatch.setattr(
        transport, "await_loader", functools.partial(order.append, "loader")
    )
    monkeypatch.setattr(
        transport, "identify", functools.partial(order.append, "identify")
    )

    def catch(data: bytes, **options: object) -> None:
        options["ready"].set()
        order.append(("catch", data, sorted(options)))

    monkeypatch.setattr(laser, "through_window", catch)
    monkeypatch.setattr(laser.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(transport, "reboot", functools.partial(order.append, "reboot"))
    monkeypatch.setattr(transport, "in_fastboot", lambda: pytest.fail("asked late"))
    transport.rehearse(b"loader")
    assert order == [
        ("catch", b"loader", ["fresh", "ready", "seconds", "stop", "trace"]),
        "reboot",
        "loader",
        "identify",
    ]


def test_rehearse_stops_early_when_the_echo_stays_in_fastboot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(SERIAL)
    stopped = threading.Event()

    def catch(
        _data: bytes,
        *,
        ready: threading.Event,
        stop: threading.Event,
        **_options: object,
    ) -> None:
        ready.set()
        assert stop.wait(5)
        stopped.set()
        said = "No preloader window was caught in 600 s"
        raise FatalError(message=said)

    monkeypatch.setattr(laser, "through_window", catch)
    monkeypatch.setattr(laser.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(transport, "reboot", lambda: None)
    monkeypatch.setattr(transport, "in_fastboot", lambda: True)
    with pytest.raises(FatalError, match="in fastboot again") as raised:
        transport.rehearse(b"loader")
    assert "nothing was written" in raised.value.message
    assert stopped.is_set()


def test_rehearse_stops_when_no_window_is_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(SERIAL)
    reboots: list[object] = []

    def catch(_data: bytes, *, ready: threading.Event, **_options: object) -> None:
        ready.set()
        said = "none came"
        raise FatalError(message=said)

    monkeypatch.setattr(laser, "through_window", catch)
    monkeypatch.setattr(laser.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(transport, "reboot", lambda: reboots.append(None))
    with pytest.raises(
        FatalError, match=r"rescue move is not shown.*none came"
    ) as stopped:
        transport.rehearse(b"loader")
    assert "nothing was written" in stopped.value.message
    assert reboots == [None]


def test_rescue_in_check_mode_loads_the_loader_and_writes_nothing(
    rig: tuple[Echo, Loader],
) -> None:
    _, loader = rig
    laser.rescue(check=True, force=False, select="a", serial=SERIAL)
    assert loader.actions == [("load", ACCESS)]
    assert laser.seals == [("access", sha(ACCESS))]


def test_rescue_without_a_selection_rehearses_the_rescue_move(
    rig: tuple[Echo, Loader],
) -> None:
    _, loader = rig
    laser.rescue(check=False, force=False, select=None, serial=SERIAL)
    assert loader.actions == [("load", ACCESS), ("rehearse", ACCESS)]


@pytest.mark.parametrize("select", ["a", "b"])
def test_rescue_writes_only_the_boot_control_block_that_selects_a_slot(
    rig: tuple[Echo, Loader], select: str
) -> None:
    _, loader = rig
    laser.rescue(check=False, force=True, select=select, serial=SERIAL)
    assert loader.actions == [
        ("load", ACCESS),
        ("flash", "misc", laser.misc_image(select)),
    ]


def test_sealed_passes_the_loaders_that_ran_on_a_laser(
    loaders: dict[str, bytes],
) -> None:
    laser.sealed(loaders["access"], "access")
    laser.sealed(loaders["uboot_a"], "uboot_a")
    with pytest.raises(FatalError, match="is not the one validated on hardware"):
        laser.sealed(loaders["access"], "uboot_a")


@pytest.mark.parametrize(
    ("problem", "said"),
    [
        ("loader-not-pinned", "not the one validated on hardware"),
        ("loader-edited", "edited after sealing"),
        ("loader-environment", "differs from the stock loader"),
        ("loader-signature", "does not verify"),
        ("loader-not-fit", "not a loader FIT"),
    ],
)
def test_sealed_refuses_what_is_not_the_loader_that_ran_on_a_laser(
    loaders: dict[str, bytes], problem: str, said: str
) -> None:
    access = loaders["access"]
    if problem == "loader-not-pinned":
        image = fit_image(b"another payload" * 25, stock=STOCK)
    elif problem == "loader-not-fit":
        image = b"\xd0\x0d\xfe\xed" + bytes(900)
    else:
        image = bytearray(access)
        if problem == "loader-edited":
            at = access.index(b"access payload")
            image[at : at + 14] = b"ACCESS PAYLOAD"
        elif problem == "loader-environment":
            at = access.index(b"u-boot\0", access.index(b"u-boot\0") + 1)
            image[at : at + 7] = b"U-Boot\0"
        else:
            at = access.rindex(b"\xbc") - 20
            image[at] ^= 0xFF
        image = bytes(image)
    with pytest.raises(FatalError, match=said):
        laser.sealed(image, "access")


def test_the_asset_names_are_laser_s() -> None:
    usb = (declaration.NAND.assets / "usb.rc").read_bytes()
    assert usb.count(b"${ro.serialno}") == 1
    assert usb.count(b"Laser-TWRP") == 1
    assert usb.count(b"laser-usb-bind") == 3  # started, named as a service, bound
    bind = declaration.NAND.assets / "bind.sh"
    assert bind.read_bytes().startswith(b"#!/sbin/sh\n")
    text = bind.read_text()
    assert "laser-usb.log" in text
    for asset in ("usb.rc", "bind.sh"):
        said = (declaration.NAND.assets / asset).read_text().lower()
        assert "brownie" not in said
        assert "cheesecake" not in said


def test_the_loader_is_recognised_by_the_name_it_lists_under(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = laser.Transport(None)
    for listed, on_usb, loader in (
        (f"{SERIAL}\t Android Fastboot\n", True, True),
        (f"{SERIAL}\tfastboot\n", True, False),
        ("", False, False),
        (
            "no permissions (missing udev rules? user is in the plugdev group?)\n",
            False,
            False,
        ),
    ):
        answers = functools.partial(lambda text: text, listed)
        monkeypatch.setattr(laser, "fastboot_devices", answers)
        assert transport.in_fastboot() is on_usb
        assert transport.listed_as_loader() is loader


def test_the_loader_stage_asks_nothing_more_after_an_upgrade_was_confirmed(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, loader = rig
    monkeypatch.setattr(name="upgrade_confirmed", target=laser.SESSION, value=True)
    pinned(monkeypatch)
    laser.stage_loader()
    assert laser.asked == []
    assert loader.actions[0] == ("load", ACCESS)


def test_the_loader_stage_skips_the_ram_load_when_the_loader_is_already_there(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, loader = rig
    loader.named = loader.resident = True
    pinned(monkeypatch)
    laser.stage_loader()
    assert loader.actions == [
        "identify",
        ("flash", "boot_b", TWRP),
        ("flash", "misc", laser.misc_image("b", recovery=True)),
        "power-cycle",
    ]


def test_the_loader_stage_uploads_the_loader_to_an_echo_in_fastboot_under_another_name(
    capsys: pytest.CaptureFixture[str],
    rig: tuple[Echo, Loader],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, loader = rig
    loader.resident = True
    pinned(monkeypatch)
    laser.stage_loader()
    assert loader.actions == [
        ("load", ACCESS),
        ("flash", "boot_b", TWRP),
        ("flash", "misc", laser.misc_image("b", recovery=True)),
        "power-cycle",
    ]
    assert laser.NOT_THE_LOADER in " ".join(capsys.readouterr().out.split())


def test_the_loader_stage_writes_twrp_to_slot_b_selects_it_and_waits_for_it(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, loader = rig
    pinned(monkeypatch)
    laser.stage_loader()
    assert laser.asked == [cannoli.first_write()]
    assert loader.actions == [
        ("load", ACCESS),
        ("flash", "boot_b", TWRP),
        ("flash", "misc", laser.misc_image("b", recovery=True)),
        "power-cycle",
    ]
    assert echo.actions == ["waited"]
    assert laser.seals == [("access", sha(ACCESS))]


def test_the_plan_names_its_steps_in_the_order_the_route_runs_them() -> None:
    plan = LOADER_UNLOCKS[declaration.LASER].plan
    assert [type(step) for step in plan] == [
        LoadRam,
        FastbootFlash,
        FastbootFlash,
        Reboot,
        Backup,
        Repack,
        Write,
        Write,
        Write,
        Write,
        Reboot,
    ]
    assert (plan[0].image, plan[0].product) == ("access", "laser")
    assert [(step.image, step.target) for step in plan[1:3]] == [
        ("boot_b", "boot_b"),
        ("misc", "misc"),
    ]
    assert [(step.image, step.target) for step in plan[6:10]] == [
        ("system_a", "system_a"),
        ("boot_a", "boot_a"),
        ("uboot_a", "uboot_a"),
        ("misc", "misc"),
    ]


def test_the_probe_hands_a_laser_to_laser_s_own_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    asked: list[str] = []
    monkeypatch.setattr(laser, "state", lambda: asked.append("laser") or State.NONE)
    monkeypatch.setattr(
        cannoli, "state", lambda: asked.append("cannoli") or State.STOCK_BOOTED
    )
    assert probe.probe() is State.NONE
    assert asked == ["laser"]


def test_the_recovery_image_carries_laser_s_usb_file_and_the_bind_script() -> None:
    built = cannoli_build.recovery(boot_image(), ramdisk(), GRAPHICS, declaration.NAND)
    assert len(built) % 4096 == 0
    assert len(built) <= declaration.NAND.boot_limit
    final = fit.Fit(built)
    assert final.prop("/configurations", "default") == declaration.NAND.recovery_config
    compressed = final.prop(cannoli_build.RAMDISK, "data")
    assert (
        final.prop(cannoli_build.RAMDISK + "/hash-1", "value")
        == hashlib.sha256(compressed).digest()
    )
    entries, headers = {}, {}
    for name, header, data in cannoli_build.read_cpio(
        lzma.decompress(compressed, format=lzma.FORMAT_ALONE)
    ):
        entries[name], headers[name] = data, header
    assets = declaration.NAND.assets
    # The tree's own init file stays as the tree built it: it starts the ring's script.
    assert entries["init.recovery.mt8512.rc"] == b"on init\n"
    assert entries["init.recovery.usb.rc"] == (assets / "usb.rc").read_bytes()
    assert entries["sbin/laser-usb-bind.sh"] == (assets / "bind.sh").read_bytes()
    # The bind script takes the mode and owner of the ramdisk's own script.
    assert (
        headers["sbin/laser-usb-bind.sh"][14:30] == headers["sbin/permissive.sh"][14:30]
    )
    assert entries["prop.default"] == (
        b"ro.adb.secure=1\n\nro.adb.secure=0\nro.twrp.headless=1\n"
    )


@pytest.mark.parametrize("stage", [laser.stage_restore, laser.stage_root])
def test_the_restore_and_root_stages_stop_at_an_adb_that_carries_nothing(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch, stage: Callable[[], None]
) -> None:
    echo, _ = rig

    def nothing() -> None:
        raise FatalError(message=laser.UNCARRIED)

    monkeypatch.setattr(echo, "carries", nothing)
    with pytest.raises(FatalError, match="did not carry a 1 KiB probe"):
        stage()
    assert laser.asked == []
    assert echo.written() == []
    assert echo.actions == ["check"]


def test_the_restore_stage_puts_stock_back_on_both_slots_and_selects_slot_a(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    aimed(monkeypatch, TARGETS[declaration.LASER]["stock"])
    laser.stage_restore()
    assert laser.asked == [cannoli.stock_write(build="8349")]
    assert echo.actions[:2] == ["check", "carries"]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
        "misc",
    ]
    assert echo.holds["system_a"] == (echo.parts / "system.img").read_bytes()
    assert echo.holds["boot_b"] == (echo.parts / "boot.img").read_bytes()
    assert echo.holds["uboot_b"] == (echo.parts / "uboot.img").read_bytes()
    assert echo.holds["misc"] == laser.misc_image("a")
    assert echo.actions[-1] == "reboot"
    assert laser.seals == []


def test_the_root_stage_backs_up_repacks_and_writes_slot_a(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    calls = repacking(monkeypatch)
    pinned(monkeypatch)
    laser.stage_root()
    assert echo.actions[:3] == ["check", "carries", "backed up"]
    assert calls[0]["key"] == b"the key"
    assert calls[0]["overlays"] == ()
    assert calls[0]["daemon"] is not calls[0]["tools"]
    assert echo.written() == ["system_a", "boot_a", "uboot_a", "misc"]
    assert echo.holds["system_a"] == BUILT
    assert echo.holds["boot_a"] == (echo.parts / "boot.img").read_bytes()
    assert echo.holds["uboot_a"] == b"loader"
    assert echo.holds["misc"] == laser.misc_image("a")
    assert laser.seals == [("uboot_a", sha(b"loader"))]
    assert echo.actions[-1] == "reboot"


def test_the_route_s_assets_are_in_place() -> None:
    assets = pathlib.Path(declaration.__file__).parent.parent / "assets" / "laser"
    assert sorted(path.name for path in assets.iterdir()) == [
        "access.json",
        "bind.sh",
        "usb.rc",
        "verity.json",
    ]
    tables = {
        name: json.loads((assets / f"{name}.json").read_text())
        for name in ("access", "verity")
    }
    assert tables["verity"]["stock_payload_sha256"] == declaration.PAYLOAD
    assert tables["verity"]["image_size"] == declaration.NAND.stock["uboot_a"][0]
    assert b"Laser-TWRP" in (assets / "usb.rc").read_bytes()


def test_the_stage_tables_count_the_step_lines_a_run_draws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    table = route.stages()
    assert table[State.NONE].steps == 3
    assert table[State.UNLOCKED_TWRP].steps == 7
    aimed(monkeypatch, TARGETS[declaration.LASER]["stock"])
    table = route.stages()
    assert table[State.NONE].steps == 3
    assert table[State.UNLOCKED_TWRP].steps == 8


def test_the_state_names_twrp_once_it_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laser, "Transport", lambda _serial=None: Loader())
    monkeypatch.setattr(laser, "adb_state", lambda: "recovery")
    monkeypatch.setattr(laser, "usb_serial", lambda: SERIAL)
    asked: list[str | None] = []

    class Deaf:
        def __init__(self, serial: str | None) -> None:
            asked.append(serial)

        @staticmethod
        def check() -> None:
            raise FatalError(message="no answer")

    monkeypatch.setattr(laser, "Recovery", Deaf)
    assert laser.state() is State.STARTING
    monkeypatch.setattr(Deaf, "check", staticmethod(lambda: None))
    assert laser.state() is State.UNLOCKED_TWRP
    assert asked == [SERIAL, SERIAL]


@pytest.mark.parametrize(
    ("fastboot", "connected", "answers", "state"),
    [
        (True, "none", {}, State.LOADER),
        (False, "unauthorized", {}, State.STOCK_BOOTED),
        (False, "offline", {}, State.NONE),
        (
            False,
            "device",
            {"getprop ro.product.device": "laser", "id -u": "0"},
            State.UNLOCKED_BOOTED,
        ),
        (
            False,
            "device",
            {
                "getprop ro.product.device": "laser",
                "getprop sys.boot_completed": "1",
                "id -u": "2000",
            },
            State.STOCK_BOOTED,
        ),
        (
            False,
            "device",
            {"getprop ro.product.device": "cannoli", "getprop sys.boot_completed": ""},
            State.BOOTED,
        ),
    ],
)
def test_the_state_names_where_the_echo_is(
    monkeypatch: pytest.MonkeyPatch,
    fastboot: bool,
    connected: str,
    answers: dict[str, str],
    state: State,
) -> None:
    loader = Loader()
    loader.resident = fastboot
    monkeypatch.setattr(laser, "Transport", lambda _serial=None: loader)
    monkeypatch.setattr(laser, "adb_state", lambda: connected)
    monkeypatch.setattr(laser, "adb_shell", lambda *, command: answers[command])
    assert laser.state() is state


def test_the_stock_stage_writes_slot_b_the_same_and_asks_about_stock_by_its_build(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, loader = rig
    pinned(monkeypatch, "stock")
    laser.stage_loader()
    assert laser.asked == [cannoli.stock_write(build="8349")]
    assert loader.actions == [
        ("load", ACCESS),
        ("flash", "boot_b", TWRP),
        ("flash", "misc", laser.misc_image("b", recovery=True)),
        "power-cycle",
    ]


def test_the_wait_for_twrp_says_its_ring_fills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(monkeypatch, TARGETS[declaration.LASER]["fireos6"])
    assert cannoli.ring() == (
        "TWRP has no screen, and fills its ring in orange once its adb is ready."
    )


@pytest.mark.usefixtures("windows")
def test_through_window_signals_when_it_is_listening() -> None:
    ready = threading.Event()
    with pytest.raises(FatalError):
        laser.through_window(b"loader", fresh=False, ready=ready, seconds=1)
    assert ready.is_set()


def test_traced_prints_the_time_and_the_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    laser.traced("tx a0")
    assert capsys.readouterr().out.strip().endswith("tx a0")


def test_transport_refuses_an_odd_serial() -> None:
    for serial in ("has space", "x" * 65, "", "sl/sh", "new\nline"):
        with pytest.raises(FatalError, match="USB serial"):
            laser.Transport(serial)
    assert laser.Transport("dash-ok_under").serial == "dash-ok_under"
    assert laser.Transport(None).serial is None


def test_two_preloader_ports_are_refused(windows: Windows) -> None:
    windows.always = [PORT, "/dev/ttyACM9"]
    with pytest.raises(FatalError, match="Multiple preloader ports"):
        laser.through_window(b"loader", fresh=False, seconds=2)
