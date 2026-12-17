from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import io
import json
import pathlib
import struct
import subprocess
import types
import zipfile
from typing import TYPE_CHECKING

import pytest
from conftest import FASTBOOT_SAID, FitTree

from firebreak import cannoli, fireos, identify, overlay, route, ubi
from firebreak.devices import (
    BISCUIT,
    BUILDS,
    DEFAULT_BUILDS,
    DEFAULTS,
    LOADER_UNLOCKS,
    TARGETS,
    brownie,
    cheesecake,
    laser,
)
from firebreak.devices import cannoli as declaration
from firebreak.plugin import Write
from firebreak.states import State
from firebreak.ui import FatalError, again, this_command

if TYPE_CHECKING:
    import collections.abc
    import threading

BUILT = b"the system image, built on the computer"
CHECKS = {"init.rc": b"on early-init\n\nimport /init.firebreak.rc\n"}
FIT = b"\xd0\x0d\xfe\xed"
MADE = ("access", "boot_b", "select-a", "select-b", "uboot_a", "uboot_b")
NO_IMAGE = "fastboot: error: cannot load '/no/such/twrp.img': No such file or directory"
OTHER = "BUILT-FOR-ANOTHER-DOT"
PHONE = identify.UsbDevice(
    manufacturer="Apple",
    product="iPhone",
    product_id=0x12A8,
    serial="",
    vendor_id=0x05AC,
)
# Taken before any fixture replaces them: the real things, for their own tests.
REAL_MADE = cannoli.made


REAL_TRANSPORT = cannoli.Transport
REAL_WAIT = cannoli.wait_recovery


SERIAL = "TEST1234"
# What this computer lists on USB: the recovery of a Cannoli, a loader's fastboot,
# and a phone, which is no Echo.
CANNOLI_TWRP = identify.UsbDevice(
    manufacturer="Amazon",
    product="Cannoli-TWRP",
    product_id=0xD001,
    serial=SERIAL,
    vendor_id=0x18D1,
)
FASTBOOT = identify.UsbDevice(
    manufacturer="",
    product="cannoli-lgoprb-v4-?",
    product_id=0x0660,
    serial=SERIAL,
    vendor_id=0x1949,
)
U_BOOT = ("uboot_a", "uboot_b")


class Clock:
    """The wait's clock: a sleep advances it, and nothing else does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        monkeypatch.setattr(cannoli.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(cannoli.time, "sleep", self.advance)

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Echo:
    """The Echo as recovery sees it: what it holds, and what firebreak did to it."""

    @staticmethod
    def volumes() -> dict[str, ubi.Volume]:
        names = (
            *ubi.A_VOLUMES,
            *ubi.B_VOLUMES,
            "misc",
            "system_b",
            *cannoli.PREREQUISITES,
            "mcupm_b",
            "scp_b",
            *cannoli.BRHGPTLK,
            "userdata",
        )
        return {
            name: ubi.Volume(name, f"/dev/ubi0_{index}", 1500000, 2000000, 0)
            for index, name in enumerate(names)
        }

    def __init__(self, serial: str | None = SERIAL) -> None:
        self.adb = ["adb", *(["-s", serial] if serial else [])]
        self.actions: list[object] = []
        self.firmware = "8349"
        self.holds: dict[str, bytes] = {}
        self.mounts = ""
        self.serial = serial

    def backup(
        self, directory: pathlib.Path, _volumes: dict[str, ubi.Volume], label: str
    ) -> None:
        self.actions.append(("backup", directory.name, label))

    def check(self) -> None:
        self.actions.append("check")

    def command(self, *arguments: str, **_kwargs: object) -> bytes:
        self.actions.append(("command", *arguments))
        return b""

    def head(self, volume: ubi.Volume, size: int) -> bytes:
        self.actions.append(("head", volume.name, size))
        held = self.holds.get(volume.name, b"")
        if not held and volume.name in {*cannoli.FIRMWARE_VOLUMES, *U_BOOT}:
            # An image firebreak can read on 8349's firmware, and none it can on a
            # unit's that came before
            held = (
                FIT if self.firmware == "8349" else b"before 8349: "
            ) + volume.name.encode()
        return held[:size]

    def raw_carries(self, partition: str, image: pathlib.Path) -> bool:
        self.actions.append(("dump_image", partition))
        return self.holds.get(partition, b"") == image.read_bytes()

    def raw_head(self, partition: str, size: int) -> bytes:
        self.actions.append(("raw_head", partition, size))
        return self.holds.get(partition, b"")[:size]

    def remote_digest(self, volume: ubi.Volume, size: int | None = None) -> str:
        if volume.name in cannoli.FIRMWARE_VOLUMES:
            # 8349's firmware while the Echo is on 8349, the launch firmware's one
            # reading while it is on that, and nothing firebreak has read on any other:
            # this is what the prerequisites and the pins compare
            if self.firmware == "8349":
                name = volume.name.replace("_b", "_a")
                return cannoli.PREREQUISITES[name][1]
            if self.firmware == "2022":
                return cannoli.LAUNCH.get(volume.name, (0, "0" * 64))[1]
            return "0" * 64
        data = self.holds.get(volume.name, volume.name.encode())
        return hashlib.sha256(data[:size] if size is not None else data).hexdigest()

    def shell(self, command: str) -> str:
        self.actions.append(("shell", command))
        return self.mounts if command == "cat /proc/mounts" else ""

    def stage_helper(self, helper: pathlib.Path) -> None:
        self.actions.append(("helper", helper.name))

    def unmounted(self, volumes: dict[str, ubi.Volume]) -> None:
        self.actions.append(("unmounted", frozenset(volumes)))

    def write(
        self,
        volume: ubi.Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        self.actions.append(("write", volume.name, image.name, squashfs))
        self.holds[volume.name] = image.read_bytes()

    def write_raw(self, partition: str, image: pathlib.Path) -> None:
        self.actions.append(("write", partition, image.name, None))
        self.holds[partition] = image.read_bytes()

    # The volumes written, by name, in order.
    def written(self) -> list[str]:
        return [action[1] for action in self.actions if action[:1] == ("write",)]


class Loader:
    """The Echo's bootloader, holding whatever image firebreak started in its RAM."""

    @staticmethod
    def variable(name: str) -> str:
        return hex(cannoli.LIMITS[name.partition(":")[2]])

    def __init__(self) -> None:
        self.actions: list[object] = []

    def fastboot(self, *arguments: str, **_kwargs: int) -> str:
        self.actions.append(("fastboot", *arguments))
        return ""

    def ram(self, image: pathlib.Path, product: str) -> None:
        self.actions.append(("ram", image.stem, product))


class Port:
    def __enter__(self) -> object:
        return self

    def __exit__(self, *_: object) -> None:
        return None


# 8888's images beside the unlock's: its firmware is 8349's, and its boot image and
# its system are its own. Both are surveyed, so the unlock can tell which a Dot holds.
@pytest.fixture
def newer(parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    return beside("8888", parts, monkeypatch)


# The default build's images, already read out, matching the pins, and surveyed by its
# boot image. The Echo holds 8349's bootloader and that build in slot A.
@pytest.fixture
def parts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader]
) -> pathlib.Path:
    monkeypatch.setattr(cannoli, "PARTS", tmp_path / "cannoli-parts")
    directory = kept()
    directory.mkdir()
    for file in dict.fromkeys(cannoli.UPGRADE_PARTS.values()):
        data = (b"hsqs" if file == "system.img" else FIT) + file.encode()
        (directory / file).write_bytes(data)
    boot = (directory / "boot.img").read_bytes()
    rig[0].holds["boot_a"] = boot
    monkeypatch.setattr(
        cannoli,
        "BOOT",
        {declaration.DEFAULT_BUILD: (len(boot), hashlib.sha256(boot).hexdigest())},
    )
    bootloader = b"NANDCFG!" + b"the 8349 bootloader"
    for index in range(4):
        image = directory / f"brhgptlk_{index}.img"
        image.write_bytes(bootloader)
        rig[0].holds[image.stem] = bootloader
    pins = {}
    for name, file in cannoli.UPGRADE_PARTS.items():
        if name not in cannoli.STOCK[declaration.DEFAULT_BUILD] or name in pins:
            continue
        data = (directory / file).read_bytes()
        pins[name] = (len(data), hashlib.sha256(data).hexdigest())
    pins["brhgptlk"] = (len(bootloader), hashlib.sha256(bootloader).hexdigest())
    monkeypatch.setattr(cannoli, "STOCK", {declaration.DEFAULT_BUILD: pins})
    monkeypatch.setattr(
        cannoli, "PREREQUISITES", {name: pins[name] for name in cannoli.PREREQUISITES}
    )
    # What an image of this world declares to the anti-rollback check; the real readers
    # have their own tests
    monkeypatch.setattr(cannoli, "fit_version", declares)
    monkeypatch.setattr(cannoli, "loader_version", declares)
    return directory


# The Echo and its bootloader as fakes, aimed at rooted Fire OS, asked nothing.
@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Echo, Loader]:
    echo, loader = Echo(), Loader()
    # What firebreak asked to do, had it a user to ask.
    asked: list[str] = []
    monkeypatch.setattr(cannoli, "asked", asked, raising=False)
    monkeypatch.setattr(cannoli, "confirm", lambda *, what, **_: asked.append(what))
    monkeypatch.setattr(cannoli, "Recovery", lambda _serial=None, **_: echo)
    monkeypatch.setattr(cannoli, "Transport", lambda _recovery: loader)
    monkeypatch.setattr(cannoli, "usb_serial", lambda: SERIAL)
    monkeypatch.setattr(cannoli, "in_fastboot", lambda: False)
    monkeypatch.setattr(cannoli, "STALE", {})
    made = tmp_path / "made"
    made.mkdir()
    for name in MADE:
        (made / f"{name}.img").write_bytes(name.encode())
    monkeypatch.setattr(cannoli, "MADE", made)
    monkeypatch.setattr(cannoli, "made", lambda **_: cannoli.Made(made))
    monkeypatch.setattr(cannoli, "loaders_of", lambda _parts, _size: {"select-a": b""})
    helper = tmp_path / "ubivol.img"
    helper.write_bytes(b"helper")
    monkeypatch.setattr(cannoli, "fetch", lambda **_: helper)
    files = declaration.BL2_CANNOLI_V1_0_0.files
    unpacked = {files["adbd"]: tmp_path / "adbd", files["tools"]: tmp_path / "tools"}
    monkeypatch.setattr(cannoli, "unpack", lambda *, download: unpacked[download])
    aimed(cannoli, monkeypatch, "fireos6")
    return echo, loader


def aimed(module: object, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Aim a module's ARGUMENTS at one of Cannoli's targets, as its command does."""
    assert isinstance(module.ARGUMENTS, argparse.Namespace)
    arguments = module.ARGUMENTS
    target = TARGETS[declaration.CANNOLI][name]
    monkeypatch.setattr(name="target", target=arguments, value=target)
    # `stock` gets the device's default build where none is named, as `unlock` gets none
    given = DEFAULT_BUILDS[declaration.CANNOLI] if target.unlock is None else ""
    monkeypatch.setattr(name="build", target=arguments, value=given)


# A backup of the Echo kept by an earlier unlock, under `tmp_path`, labelled as
# `label` says, every volume of it whole.
def backed_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, label: str | None = None
) -> pathlib.Path:
    monkeypatch.setattr(cannoli, "backup_root", lambda: tmp_path / "backups")
    directory, kept_label = cannoli.backup_of(cannoli.Recovery())
    directory.mkdir(parents=True)
    volumes = {}
    for name in ubi.BACKUP_VOLUMES:
        data = name.encode()
        (directory / f"{name}.bin").write_bytes(data)
        volumes[name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    report = {
        "bundle": label or kept_label,
        "format": 1,
        "product": "cannoli",
        "serial": SERIAL,
        "volumes": volumes,
    }
    (directory / "backup.json").write_text(json.dumps(report))
    return directory


# Another build's images beside the default build's, in a directory of their own: its
# boot image and its system are its own, and so is every image in `own`; the rest of
# its firmware is the default build's.
def beside(
    build: str,
    parts: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    own: tuple[str, ...] = (),
) -> pathlib.Path:
    directory = cannoli.PARTS.with_name(f"{cannoli.PARTS.name}-{build}")
    directory.mkdir()
    pins = dict(cannoli.STOCK[declaration.DEFAULT_BUILD])
    volumes = {
        "boot.img": "boot_a",
        "mcupm.img": "mcupm_a",
        "scp.img": "scp_a",
        "system.img": "system_a",
        "tee1.img": "tee1",
        "tee2.img": "tee2",
        "uboot.img": "uboot_a",
    }
    for file in (
        *dict.fromkeys(cannoli.UPGRADE_PARTS.values()),
        *(f"brhgptlk_{index}.img" for index in range(4)),
    ):
        data = (parts / file).read_bytes()
        if file not in {"boot.img", "system.img"} and file not in own:
            (directory / file).write_bytes(data)
            continue
        if file in {"boot.img", "system.img"}:
            data = f"{build}'s ".encode() + data
        else:
            data = FIT + f"of {build} ".encode() + data[len(FIT) :]
        pins[volumes[file]] = (len(data), hashlib.sha256(data).hexdigest())
        if file == "boot.img":
            monkeypatch.setattr(
                cannoli, "BOOT", {**cannoli.BOOT, build: pins["boot_a"]}
            )
        (directory / file).write_bytes(data)
    monkeypatch.setattr(cannoli, "STOCK", {**cannoli.STOCK, build: pins})
    return directory


# An Echo in TWRP whose adb answers on the `answers`-th check of the wait, or never,
# on a computer whose USB list is `usb`.
def deaf(
    monkeypatch: pytest.MonkeyPatch,
    *,
    answers: int | None = None,
    usb: collections.abc.Callable[[], list[identify.UsbDevice]],
) -> Echo:
    echo = cannoli.Recovery()
    real_check, checks = echo.check, 0

    def check() -> None:
        nonlocal checks
        checks += 1
        if answers is None or checks < answers:
            raise FatalError(message=cannoli.ADB_FAILED)
        real_check()

    monkeypatch.setattr(echo, "check", check)
    monkeypatch.setattr(cannoli, "devices", lambda **_: "List of devices attached\n")
    monkeypatch.setattr(identify, "usb_devices", usb)
    identify.SESSION.usb_read = None
    return echo


# What an image of the fakes' world declares to the anti-rollback check: the digit
# after its magic where there is one, and otherwise what every surveyed image declares.
def declares(data: bytes) -> int | None:
    for magic, surveyed in ((FIT, 2), (b"NANDCFG!", 1)):
        if data.startswith(magic):
            first = data[len(magic) : len(magic) + 1]
            return int(first) if first.isdigit() else surveyed
    return None


# Where the route keeps the images it read out of one build's OTA.
def kept(build: str = declaration.DEFAULT_BUILD) -> pathlib.Path:
    return cannoli.nand(build=build).parts


def layer(
    tmp_path: pathlib.Path, name: str, *, build: str = declaration.DEFAULT_BUILD
) -> overlay.Overlay:
    """Give a layer named `name`, made for `build`, with one file.

    Returns:
        The layer, read from a ZIP under `tmp_path`.

    """
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as zipped:
        zipped.writestr(
            "overlay.json",
            json.dumps({
                "build": build,
                "files": [
                    {
                        "like": "system/bin",
                        "member": "tool",
                        "mode": "755",
                        "path": f"system/{name}/tool",
                    }
                ],
                "format": 1,
                "imports": [],
                "name": name,
                "policy": [],
                "version": "1",
            }),
        )
        zipped.writestr("tool", b"#!/system/bin/sh\n")
    source = tmp_path / f"{name}.zip"
    source.write_bytes(held.getvalue())
    return overlay.load(source)


# Make the bootloader listen through a fake port, answering on the nth round.
def loader_that(monkeypatch: pytest.MonkeyPatch, *, answers: int) -> list[str]:
    order: list[str] = []

    def listen(_seconds: float = 45, *, ready: threading.Event | None = None) -> object:
        order.append("listen")
        assert ready is not None
        ready.set()
        if len(order) < answers:
            raise FatalError(message=cannoli.NO_PRELOADER)
        return Port()

    def upload(_port: object, _data: bytes, **_options: object) -> None:
        order.append("upload")

    monkeypatch.setattr(cannoli.bl2, "listen", listen)
    monkeypatch.setattr(cannoli.bl2, "upload", upload)
    return order


# A real transport on a fake Echo: stdin is a terminal or not, as asked.
def ram_rig(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, *, tty: bool, **said: str
) -> tuple[object, Echo]:
    echo = Echo()
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = echo, []
    monkeypatch.setattr(cannoli.sys, "stdin", types.SimpleNamespace(isatty=lambda: tty))
    monkeypatch.setattr(
        REAL_TRANSPORT,
        "variable",
        lambda self, name: said[name],  # ruff: ignore[unused-lambda-argument]
    )
    (tmp_path / "access.img").write_bytes(b"image")
    return real, echo


def ran(
    monkeypatch: pytest.MonkeyPatch, reply: bytes, code: int = 0
) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(arguments: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
        calls.append(arguments)
        return subprocess.CompletedProcess(arguments, code, stdout=reply)

    monkeypatch.setattr(cannoli.subprocess, "run", run)
    return calls


# Makes the repack a no-op that records what it was given.
def repacking(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[dict]:
    repacked: list[dict] = []

    def repack(**kwargs: object) -> tuple[bytes, dict[str, bytes]]:
        repacked.append(kwargs)
        return BUILT, CHECKS

    monkeypatch.setattr(cannoli.cannoli_repack, "repack", repack)
    (tmp_path / "adbd").mkdir()
    (tmp_path / "tools").mkdir()
    return repacked


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_8888_is_not_asked_about_once_a_dot_has_run_it(
    monkeypatch: pytest.MonkeyPatch,
    newer: pathlib.Path,
    rig: tuple[Echo, Loader],
    tmp_path: pathlib.Path,
) -> None:
    repacking(monkeypatch, tmp_path)
    builds = BUILDS[declaration.CANNOLI]
    monkeypatch.setitem(
        builds, "8888", dataclasses.replace(builds["8888"], verified=True)
    )
    echo, _ = rig
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.holds["boot_a"] == (newer / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig")
def test_a_b_partition_of_the_wrong_size_stops_before_anything_is_flashed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    monkeypatch.setattr(Loader, "variable", staticmethod(lambda _name: "0x10"))
    with pytest.raises(FatalError, match="Unexpected Cannoli B partition size"):
        cannoli.stage_loader()
    loader = cannoli.Transport(None)
    assert not any(action[:2] == ("fastboot", "flash") for action in loader.actions)


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize(
    ("kept", "goes_on"),
    [
        ("bl2-cannoli-v1.0.0 ", True),
        ("bl2-cannoli-v1.0.0 0f82f24d1832", True),
        ("preloader-brownie-v1.0.0 413166233500", False),
    ],
)
def test_a_backup_follows_the_unlock_and_not_the_recovery_release(
    kept: str, goes_on: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # The label ends with the recovery archive the backup was made under, which a
    # release changes: the first unlock's backup is gone on from all the same.
    monkeypatch.setattr(cannoli, "backup_root", lambda: tmp_path / "backups")
    backed_up(monkeypatch, tmp_path, kept)
    assert cannoli.resumable(cannoli.Recovery()) is goes_on


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_boot_image_a_stopped_run_left_gets_the_unlock_s_build_written_over_it(
    *,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    parts: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    # A run that stopped while it wrote boot_a leaves the volume mid-update: its build
    # cannot be read, and unlock writes 8349 over it as it did before builds were read
    repacking(monkeypatch, tmp_path)
    backed_up(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = b"the start of a boot image"
    volumes = echo.volumes()
    volumes["boot_a"] = dataclasses.replace(volumes["boot_a"], updating=1)
    echo.volumes = lambda: volumes
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["boot_a"] == (parts / "boot.img").read_bytes()
    said = " ".join(capsys.readouterr().out.split())
    assert (
        "Slot A's boot image is incomplete, as a run that stopped while it was written"
        " leaves it, so the build it held cannot be read: firebreak writes Fire OS 6"
        " 8349 over it"
    ) in said


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_boot_image_shorter_than_any_surveyed_one_is_said_by_what_it_holds(
    rig: tuple[Echo, Loader],
) -> None:
    echo, _ = rig
    volumes = echo.volumes()
    volumes["boot_a"] = dataclasses.replace(volumes["boot_a"], used=4)
    echo.volumes = lambda: volumes
    with pytest.raises(
        FatalError, match="a Fire OS build firebreak does not know"
    ) as stopped:
        cannoli.stage_root()
    assert (
        "as the boot image in boot_a says: it holds 4 bytes, where the shortest"
        f" boot image surveyed is {min(size for size, _ in cannoli.BOOT.values())}"
        " bytes. So nothing is written to it."
    ) in " ".join(stopped.value.message.split())


@pytest.mark.usefixtures("rig", "parts")
def test_a_bootloader_declaring_more_than_the_build_s_stops_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.holds["brhgptlk_2"] = b"NANDCFG!2 a bootloader no survey has read"
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8349's bootloader declares anti-rollback version 1, below the 2"
            r" this Echo's firmware already runs, so its eFuse would refuse it. Nothing"
            r" was written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_a_bootloader_that_is_8349_s_already_is_neither_asked_about_nor_written(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]


@pytest.mark.usefixtures("rig", "parts")
@pytest.mark.parametrize("held", [b"NANDCFG!0 an older bootloader", b"unreadable"])
def test_a_bootloader_write_that_may_raise_the_efuse_says_so(
    held: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # The bootloader burns its own version upward when it starts, and whether BL2
    # refuses a lower one is not known: over one that declares less, or nothing
    # firebreak can read, the unlock's question says the write may be one-way
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    for name in cannoli.BRHGPTLK:
        echo.holds[name] = held
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "write the 8349 bootloader, four volumes, which a 2022 unit needs for its"
            " LED ring, which may be one-way: this Echo's bootloader declares a lower"
            " anti-rollback version than the build's, or none firebreak can read, and"
            " the build's burns the eFuse up to its own when it first starts"
        )
    ]
    assert echo.written()[:4] == list(cannoli.BRHGPTLK)


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_build_firebreak_does_not_know_stops_before_slot_a_is_written(
    rig: tuple[Echo, Loader],
) -> None:
    echo, _ = rig
    image = b"the boot image of a build no survey has read"
    echo.holds["boot_a"] = image
    with pytest.raises(
        FatalError, match="a Fire OS build firebreak does not know"
    ) as stopped:
        cannoli.stage_root()
    assert cannoli.asked == []
    assert not echo.written()
    said = " ".join(stopped.value.message.split())
    assert said.startswith(
        "Slot A holds a Fire OS build firebreak does not know, as the boot image in"
        " boot_a says: "
    )
    # One read for each size of boot image among the surveyed builds, the largest first
    assert (
        "; ".join(
            f"over its first {size} bytes, sha256"
            f" {hashlib.sha256(image[:size]).hexdigest()}"
            for size in sorted(
                {size for size, _ in cannoli.BOOT.values()}, reverse=True
            )
        )
        in said
    )
    assert "docs/cannoli.md says how to put a stock build back on both slots" in said


@pytest.mark.usefixtures("rig", "parts")
def test_a_changed_slot_b_is_never_left_for_rooted_fire_os(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    loader = cannoli.Transport(None)
    original = echo.write

    def write(
        volume: ubi.Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        original(volume, image, squashfs)
        if volume.name == "uboot_a":
            echo.holds["boot_b"] = b"something else"

    monkeypatch.setattr(echo, "write", write)
    with pytest.raises(FatalError, match="Recovery slot B changed"):
        cannoli.stage_root()
    assert ("ram", "select-a", declaration.BCB) not in loader.actions


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_declined_first_run_of_8888_leaves_slot_a_as_it_is(
    monkeypatch: pytest.MonkeyPatch, newer: pathlib.Path, rig: tuple[Echo, Loader]
) -> None:
    echo, _ = rig
    boot = (newer / "boot.img").read_bytes()
    echo.holds["boot_a"] = boot

    def declining(**_: object) -> None:
        raise FatalError(message="declined")

    monkeypatch.setattr(cannoli, "confirm", declining)
    with pytest.raises(FatalError, match="declined"):
        cannoli.stage_root()
    assert not echo.written()
    assert echo.holds["boot_a"] == boot


@pytest.mark.usefixtures("rig", "parts")
def test_a_dot_on_older_firmware_gets_the_default_build_s_firmware_with_its_stock(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path
) -> None:
    # A unit on a build before 8349, in TWRP. Its firmware is nothing firebreak has
    # read, so it declares no version, and nothing holds 8349's back; the question
    # says the write may be one-way, as the upgrade's does.
    echo = cannoli.Recovery()
    echo.firmware = "7577"
    aimed(cannoli, monkeypatch, "stock")
    cannoli.stage_restore()
    assert cannoli.asked == [
        (
            "put stock Fire OS 8349 back on both slots with its TEE, SCP and MCUPM"
            " where they differ, TWRP gone, which may be one-way: this Echo's MCUPM,"
            " SCP, TEE, U-Boot declare a lower anti-rollback version than the"
            " build's, or none firebreak can read, and the first boot of the build's"
            " burns the eFuse up to it"
        )
    ]
    # Slot A, then the co-processors and the TEE pair last, then slot B
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "mcupm_a",
        "mcupm_b",
        "scp_a",
        "scp_b",
        "tee1",
        "tee2",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for name in cannoli.FIRMWARE_VOLUMES:
        file = cannoli.UPGRADE_PARTS[name]
        assert echo.holds[name] == (parts / file).read_bytes()


def test_a_fastboot_variable_is_read_whatever_the_bootloader_prefixes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    ran(monkeypatch, b"(bootloader) product: cannoli\nFinished. Total time: 0.001s\n")
    assert real.variable("product") == "cannoli"
    ran(monkeypatch, b"product: cannoli-bcb-1\nall: Finished\n")
    assert real.variable("product") == "cannoli-bcb-1"
    ran(monkeypatch, b"nothing here")
    with pytest.raises(FatalError, match="response was incomplete"):
        real.variable("product")


@pytest.mark.parametrize("said", ["37.0.0 took it", "37.0.3 took it"])
def test_a_flash_goes_on_past_what_the_loader_cannot_answer(
    monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    output = FASTBOOT_SAID[said][1]
    ran(monkeypatch, output)
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    assert real.fastboot("flash", "boot_b", "x") == output.decode()


@pytest.mark.usefixtures("rig", "parts")
@pytest.mark.parametrize(
    "backup", [None, "{}", "[]", "another unlock", "a file gone", "a file changed"]
)
def test_a_half_written_boot_image_with_no_backup_to_go_on_from_stops_the_unlock(
    backup: str | None, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # A stopped `stock` leaves slot A half-written with no backup of it, and one of
    # it cannot be made: the run stops before anything is written, where it would
    # say it writes 8349 and then stop at the backup
    monkeypatch.setattr(cannoli, "backup_root", lambda: tmp_path / "backups")
    if backup is not None:
        other = "an unlock of another name" if backup == "another unlock" else None
        directory = backed_up(monkeypatch, tmp_path, other)
        if backup in {"{}", "[]"}:
            (directory / "backup.json").write_text(backup)
        elif backup == "a file gone":
            (directory / "misc.bin").unlink()
        elif backup == "a file changed":
            (directory / "boot_a.bin").write_bytes(b"not what was backed up")
    echo = cannoli.Recovery()
    volumes = echo.volumes()
    volumes["boot_a"] = dataclasses.replace(volumes["boot_a"], updating=1)
    echo.volumes = lambda: volumes
    with pytest.raises(
        FatalError,
        match=(
            "this computer holds no backup of the Echo from the unlock that was"
            " writing it"
        ),
    ):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_layer_for_a_build_firebreak_does_not_list_stops_before_the_echo_is_touched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    layer(tmp_path, "port", build="0000")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    echo = cannoli.Recovery()
    with pytest.raises(
        FatalError,
        match=r"port 1 is made for Fire OS 6 0000, a build unlock puts on no Echo"
        r" Dot \(5th Generation\)",
    ):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.actions == []


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_layer_for_a_build_no_dot_has_run_asks_first(
    monkeypatch: pytest.MonkeyPatch, newer: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    # A Dot on 8349 and a layer made for 8888: the Dot is put on rooted 8888 with the
    # layer in it, as no layer being given would ask before rooting 8888
    repacked = repacking(monkeypatch, tmp_path)
    port = layer(tmp_path, "port", build="8888")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    echo = cannoli.Recovery()
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8888 is not yet verified on hardware for the Echo Dot "
            "(5th Generation), so firebreak asks before it writes one"
        )
    ]
    assert repacked[0]["overlays"] == (port,)
    assert echo.holds["boot_a"] == (newer / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_layer_for_a_build_unlock_roots_on_no_dot_stops_before_the_echo_is_touched(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    # 7577 is listed, but its loaders would be patches on another U-Boot: no layer can
    # ask for it
    beside("7577", parts, monkeypatch, own=("tee1.img", "tee2.img"))
    layer(tmp_path, "port", build="7577")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    echo = cannoli.Recovery()
    with pytest.raises(FatalError, match="made for Fire OS 6 7577"):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.actions == []


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_a_layer_puts_its_build_on_a_dot_on_another_one(
    *,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    newer: pathlib.Path,
    parts: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    # A Dot on 8888 and a layer made for 8349, the build Echo Dot Assist pins: the Dot
    # is put on rooted 8349 with the layer in it, and told so. 8349 has run, so it is
    # asked nothing.
    repacked = repacking(monkeypatch, tmp_path)
    port = layer(tmp_path, "port")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert repacked[0]["overlays"] == (port,)
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["boot_a"] == (parts / "boot.img").read_bytes()
    said = " ".join(capsys.readouterr().out.split())
    assert (
        "This Echo Dot (5th Generation) runs Fire OS 6 8888; a layer is made for"
        " 8349, which firebreak puts on it"
    ) in said


@pytest.mark.usefixtures("rig", "parts")
def test_a_layer_that_cannot_be_read_stops_before_the_echo_is_touched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    echo = cannoli.Recovery()
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "nowhere.zip",), raising=False
    )
    with pytest.raises(FatalError, match="the layer cannot be read"):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.actions == []


@pytest.mark.usefixtures("rig")
def test_a_listed_twrp_that_adb_answers_as_some_other_recovery_is_no_missing_driver(
    *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", "win32")
    Clock(monkeypatch)
    echo = cannoli.Recovery()

    def other() -> None:
        raise FatalError(message="Recovery is not Cannoli")

    monkeypatch.setattr(echo, "check", other)
    monkeypatch.setattr(identify, "usb_devices", lambda: [CANNOLI_TWRP])
    identify.SESSION.usb_read = None
    with pytest.raises(FatalError) as caught:
        REAL_WAIT(echo)
    assert caught.value.message == (
        "TWRP did not answer within 3 minutes, and this computer sees TWRP on USB as"
        " 18d1:d001, Cannoli-TWRP, but adb does not answer as the TWRP this route"
        f" wrote: Recovery is not Cannoli. Nothing has been written to slot A. Keep"
        f" slot B selected and run {this_command()} again, which restarts into TWRP."
        " If it fails the same way, docs/troubleshooting.md has more."
    )
    said = " ".join(capsys.readouterr().out.split())
    assert "This run goes on by itself" not in said
    assert "no driver adb can use" not in said


@pytest.mark.usefixtures("rig")
def test_a_loader_left_in_ram_by_an_earlier_run_is_not_started_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cannoli, "in_fastboot", lambda: True)
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    cannoli.stage_loader()
    loader = cannoli.Transport(None)
    assert ("ram", "access", "cannoli") not in loader.actions
    assert ("ram", "select-a", declaration.BCB) in loader.actions


def test_a_recovery_that_is_not_ready_yet_is_only_starting(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")

    def not_yet() -> None:
        raise FatalError(message="Boot Cannoli slot B TWRP first")

    monkeypatch.setattr(echo, "check", not_yet)
    assert cannoli.state() == State.STARTING


@pytest.mark.usefixtures("rig")
def test_a_step_firebreak_cannot_carry_out_stops_the_plan(
    tmp_path: pathlib.Path,
) -> None:
    carrying = cannoli.Carrying(
        made=cannoli.Made(tmp_path),
        parts=cannoli.Parts(tmp_path),
        recovery=cannoli.Recovery(),
        stock=False,
        transport=cannoli.Transport(None),
    )
    with pytest.raises(FatalError, match="cannot carry out: object"):
        carrying.perform(object())


@pytest.mark.usefixtures("rig", "parts")
def test_a_surveyed_build_firebreak_does_not_list_gets_rooted_8349(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The survey read more builds than firebreak lists: for one of those there is no
    # OTA to root it from, so the Echo gets the target's build, and is asked nothing
    surveyed = b"the boot image of a build the survey read alone"
    monkeypatch.setattr(
        cannoli,
        "BOOT",
        {**cannoli.BOOT, "0000": (len(surveyed), hashlib.sha256(surveyed).hexdigest())},
    )
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = surveyed
    assert cannoli.rooted_build(echo) == declaration.DEFAULT_BUILD
    assert cannoli.asked == []


@pytest.mark.usefixtures("rig")
def test_a_twrp_listed_twice_without_a_driver_is_warned_of_once_and_the_wait_goes_on(
    *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", "win32")
    clock = Clock(monkeypatch)
    listings = iter([
        [CANNOLI_TWRP],
        [CANNOLI_TWRP],
        [],
        [CANNOLI_TWRP],
        [CANNOLI_TWRP],
    ])
    echo = deaf(monkeypatch, answers=22, usb=lambda: next(listings, []))
    REAL_WAIT(echo)
    said = " ".join(capsys.readouterr().out.split())
    # Listed on the two first reads, 10 s apart, then gone and back twice over.
    assert said.count("This run goes on by itself once adb sees the Echo.") == 1
    assert "Windows has no driver adb can use for it" in said
    assert clock.now == 42  # adb answered on the 22nd check, two seconds apart


@pytest.mark.usefixtures("rig", "parts")
def test_a_unit_on_8349_already_is_asked_nothing_and_written_nothing() -> None:
    echo = cannoli.Recovery()
    cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_a_unit_upgraded_by_an_older_tool_gets_its_bootloader_during_the_install(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    del echo.holds["brhgptlk_2"]
    cannoli.stage_root()
    assert cannoli.asked == [cannoli.BOOTLOADER]
    assert "eFuse" not in cannoli.asked[0]
    assert echo.written() == ["brhgptlk_2", "system_a", "boot_a", "uboot_a"]


def test_a_variable_the_loader_has_not_names_fastboot_s_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran(monkeypatch, FASTBOOT_SAID["37.0.3 getvar unheard"][1])
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    with pytest.raises(FatalError) as stopped:
        real.variable("is-userspace")
    assert stopped.value.message == (
        "Fastboot reported failure: getvar:is-userspace FAILED (remote:"
        " 'Variable not implemented')"
    )


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_an_empty_boot_volume_gets_the_build_a_layer_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    layer(tmp_path, "port", build="8888")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    backed_up(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    volumes = echo.volumes()
    volumes["boot_a"] = dataclasses.replace(volumes["boot_a"], used=0)
    echo.volumes = lambda: volumes
    hashed: list[object] = []
    monkeypatch.setattr(cannoli, "installed_build", hashed.append)
    assert cannoli.rooted_build(echo, cannoli.layers()) == "8888"
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8888 is not yet verified on hardware for the Echo Dot "
            "(5th Generation), so firebreak asks before it writes one"
        )
    ]
    # Nothing of boot_a is hashed: a volume that holds nothing has no build to tell
    assert hashed == []


@pytest.mark.usefixtures("rig", "parts")
def test_an_older_build_that_ships_other_firmware_is_brought_to_8349_as_before(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    # 7577's table pins another TEE than 8349's, so the loaders are not made for it:
    # it gets the target's build, and is asked nothing. On a Dot its firmware is
    # brought up to 8349's first, as the upgrade's own tests have it.
    repacking(monkeypatch, tmp_path)
    older = beside("7577", parts, monkeypatch, own=("tee1.img", "tee2.img"))
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = (older / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["boot_a"] == (parts / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts")
def test_an_older_build_that_ships_the_unlock_s_firmware_is_rooted_in_place(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    parts: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    # 8149 ships 8349's firmware byte for byte, so the loaders fit it: it is rooted
    # where it stands, from its own system and with its own boot image. No Dot has
    # run rooted 8149, so that is asked first.
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", parts, monkeypatch)
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = (older / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8149 is not yet verified on hardware for the Echo Dot "
            "(5th Generation), so firebreak asks before it writes one"
        )
    ]
    assert repacked[0]["stock"] == older / "system.img"
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["system_a"] == BUILT
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()
    assert echo.holds["boot_a"] != (parts / "boot.img").read_bytes()
    # A run from rooted 8149 that was asked to put 8349 on and stopped before slot A
    # was written lands here too: it is told how to be asked again
    assert (
        "Slot A holds Fire OS 6 8149, which firebreak roots where it stands. Run the"
        " command again once the Echo is in rooted Fire OS to be asked about 8349 in"
        " its place."
    ) in " ".join(capsys.readouterr().out.split())


@pytest.mark.usefixtures("rig", "parts")
def test_an_older_build_whose_upgrade_was_confirmed_is_rooted_on_the_unlock_s(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    parts: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    # A run that found the Dot in rooted 8149 asked to put 8349 in its place: the root
    # from TWRP takes 8349, not the build slot A holds
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", parts, monkeypatch)
    echo = cannoli.Recovery()
    echo.holds["boot_a"] = (older / "boot.img").read_bytes()
    monkeypatch.setattr(name="upgrade_confirmed", target=cannoli.SESSION, value=True)
    cannoli.stage_root()
    assert cannoli.asked == []
    assert repacked[0]["stock"] == parts / "system.img"
    assert "roots where it stands" not in capsys.readouterr().out
    assert echo.holds["boot_a"] == (parts / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_an_ota_part_of_another_build_is_refused_by_the_pins_of_the_build_asked_for(
    newer: pathlib.Path,
) -> None:
    # 8888's boot image is not 8349's: a run that asks for 8349 stops on it.
    with pytest.raises(FatalError) as stopped:
        cannoli.verify_parts(cannoli.Parts(newer), declaration.DEFAULT_BUILD)
    assert stopped.value.message == (
        "OTA part differs from the pinned 8349 image: boot.img"
    )
    cannoli.verify_parts(cannoli.Parts(newer), "8888")


@pytest.mark.parametrize(
    ("file", "content"),
    [
        ("tee1.img", b"not the pinned TEE"),
        ("boot.img", FIT + b"another boot"),
        ("system.img", b"hsqs" + b"another system"),
        ("uboot.img", FIT + b"another bootloader"),
        ("brhgptlk_2.img", b"NANDCFG!" + b"the launch bootloader"),
    ],
)
def test_an_ota_part_that_is_not_the_pinned_8349_one_is_refused(
    parts: pathlib.Path, *, content: bytes, file: str
) -> None:
    (parts / file).write_bytes(content)
    with pytest.raises(FatalError, match="differs from the pinned"):
        cannoli.verify_parts(cannoli.Parts(parts), declaration.DEFAULT_BUILD)


@pytest.mark.usefixtures("rig", "parts")
def test_an_ota_part_too_big_for_its_volume_is_refused_before_the_efuse_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    volumes = Echo.volumes()
    volumes["tee1"] = ubi.Volume("tee1", "/dev/ubi0_9", 1500000, 10, 0)
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    with pytest.raises(FatalError, match="OTA part exceeds its volume: tee1"):
        cannoli.stage_upgrade()
    assert cannoli.asked == []


def test_both_nand_routes_are_made_from_the_build_their_unlock_installs() -> None:
    # The recovery, the loaders, the rooted system and the upgrade are read out of the
    # device's default build's OTA, whoever the Echo is: so that has to be the build
    # its unlock installs.
    for device in LOADER_UNLOCKS:
        unlocked = TARGETS[device][DEFAULTS[device]]
        assert unlocked.installs.build == DEFAULT_BUILDS[device]


@pytest.mark.usefixtures("rig")
def test_building_the_rooted_system_image_is_a_step_of_its_own(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli, "repacked", lambda **_options: (b"built", {}))
    carrying = cannoli.Carrying(
        daemon=tmp_path / "adbd",
        made=cannoli.Made(tmp_path),
        parts=cannoli.Parts(tmp_path),
        recovery=cannoli.Recovery(),
        stock=False,
        tools=tmp_path,
        transport=cannoli.Transport(None),
    )
    carrying.perform(declaration.Repack())
    assert "build the rooted system image" in cannoli.PROGRESS.line
    assert (tmp_path / "system_a.img").read_bytes() == b"built"


@pytest.mark.usefixtures("rig", "parts")
def test_declared_reads_the_highest_version_of_each_kind_off_the_echo() -> None:
    echo = cannoli.Recovery()
    echo.holds |= {
        "tee1": FIT + b"3 a TEE no survey has read",
        "tee2": FIT + b"a TEE the survey read",
        "uboot_a": FIT + b"the U-Boot",
        "uboot_b": b"erased",
    }
    volumes = echo.volumes()
    volumes["scp_b"] = dataclasses.replace(volumes["scp_b"], updating=1)
    volumes["mcupm_b"] = dataclasses.replace(volumes["mcupm_b"], used=0)
    echo.volumes = lambda: volumes
    assert cannoli.declared(echo) == {
        "MCUPM": 2,
        "SCP": 2,
        "TEE": 3,
        "U-Boot": 2,
        "bootloader": 1,
    }
    # Each volume as far as it is used, and the start of each bootloader partition
    assert ("head", "tee1", volumes["tee1"].used) in echo.actions
    assert ("head", "uboot_b", volumes["uboot_b"].used) in echo.actions
    assert ("raw_head", "brhgptlk_3", cannoli.BOOTLOADER_BYTES) in echo.actions
    # A volume being updated, or holding nothing, is not read
    assert not any(action[:2] == ("head", "scp_b") for action in echo.actions)
    assert not any(action[:2] == ("head", "mcupm_b") for action in echo.actions)


def test_each_stock_build_s_images_are_pinned_as_the_survey_read_them() -> None:
    # `firebreak survey` read these out of Amazon's own OTAs; docs/devices.md has them.
    survey = pathlib.Path(declaration.__file__).with_name("cannoli-partitions.csv")
    with survey.open(newline="") as source:
        rows = {(row["build"], row["partition"]): row for row in csv.DictReader(source)}
    named = {
        "boot_a": "boot",
        "brhgptlk": "brhgptlk_0",
        "mcupm_a": "mcupm",
        "scp_a": "scp",
        "system_a": "system",
        "uboot_a": "uboot",
    }
    surveyed = {}
    for build, pins in cannoli.STOCK.items():
        label = f"Fire OS 6 {build}"
        for volume, (size, checksum) in pins.items():
            row = rows[label, named.get(volume, volume)]
            assert (int(row["bytes"]), row["sha256"]) == (size, checksum), (
                build,
                volume,
            )
            surveyed[build, volume] = checksum
            # The route writes one bootloader image to the four brhgptlk partitions
            for index in range(4):
                assert rows[label, f"brhgptlk_{index}"]["sha256"] == pins["brhgptlk"][1]
    firmware = set(cannoli.FIRMWARES["8149"])
    for build, first in cannoli.SHIPS.items():
        # Each build ships the firmware `SHIPS` names for it, and no mix of another's
        assert {name: surveyed[build, name] for name in firmware} == {
            name: surveyed[first, name] for name in firmware
        }
    # What the unlock needs is what every build from 8149 on ships
    assert all(
        surveyed[build, name] == surveyed["8349", name]
        for build in cannoli.SHIPS
        if int(build) >= 8149
        for name in cannoli.PREREQUISITES
    )
    assert {name: surveyed["8349", name] for name in firmware} == {
        name: pins[1] for name, pins in cannoli.FIRMWARES["8149"].items()
    }


def test_every_stock_build_is_pinned_and_its_ota_is_named_for_cannoli_and_it() -> None:
    builds = BUILDS[declaration.CANNOLI]
    assert set(cannoli.STOCK) == set(builds) == set(cannoli.BOOT) == set(cannoli.ROOTFS)
    assert set(cannoli.STOCK[declaration.DEFAULT_BUILD]) - set(
        cannoli.FIRMWARES["8149"]
    ) == {"boot_a", "system_a"}
    for build, download in builds.items():
        assert download.name.startswith("update-kindle-cannoli-NS")
        assert f"_user_{build}_" in download.name
    # Restored to and unlocked from on a Dot: the default build alone
    assert [build for build, ota in builds.items() if ota.verified] == [
        declaration.DEFAULT_BUILD
    ]
    # Every build starts stock with adb off
    assert declaration.CONFIG.adb_off_builds == frozenset(builds)


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_extracted_reads_8888_s_images_out_of_8888_s_ota(
    newer: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {file.name: file.read_bytes() for file in newer.iterdir()}
    (newer / "system.img").unlink()
    asked: list[str] = []
    filled: list[pathlib.Path] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        filled.append(work)
        for name in wanted:
            if not (work / f"{name}.img").is_file():
                (work / f"{name}.img").write_bytes(held[f"{name}.img"])

    def download(*, build: str, **_: object) -> pathlib.Path:
        asked.append(build)
        return newer / "ota.bin"

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(cannoli.updates, "download", download)
    assert (
        cannoli.extracted(build="8888").image("system_a").read_bytes()
        == held["system.img"]
    )
    # The unlock's build's images, kept beside them, are neither read nor written
    assert asked == ["8888"]
    assert filled == [newer]


@pytest.mark.usefixtures("rig")
def test_extracted_reads_missing_images_out_of_the_ota(
    parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {file.name: file.read_bytes() for file in parts.iterdir()}
    (parts / "tee2.img").unlink()
    seen: list[tuple[str, ...]] = []
    asked: list[str] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        seen.append(wanted)
        for name in wanted:
            (work / f"{name}.img").write_bytes(held[f"{name}.img"])

    def download(*, build: str, **_: object) -> pathlib.Path:
        asked.append(build)
        return parts / "ota.bin"

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(cannoli.updates, "download", download)
    assert cannoli.extracted().image("tee2") == parts / "tee2.img"
    assert asked == [declaration.DEFAULT_BUILD]
    assert set(seen[0]) == {
        *cannoli.BRHGPTLK,
        "boot",
        "mcupm",
        "scp",
        "system",
        "tee1",
        "tee2",
        "uboot",
    }


@pytest.mark.usefixtures("rig")
def test_extracted_reads_the_ota_once(
    parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the OTA was read again")

    monkeypatch.setattr(cannoli.updates, "download", never)
    monkeypatch.setattr(cannoli, "extract", never)
    found = cannoli.extracted()
    assert found.image("boot_a") == parts / "boot.img"
    assert found.image("brhgptlk_3") == parts / "brhgptlk_3.img"


def test_fastboot_names_the_echo_only_when_the_loader_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = ran(monkeypatch, b"OKAY")
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    real.fastboot("reboot")
    real.recovery.serial, real.target = SERIAL, ["-s", SERIAL]
    real.fastboot("getvar", "product")
    assert calls == [
        ["fastboot", "reboot"],
        ["fastboot", "-s", SERIAL, "getvar", "product"],
    ]


@pytest.mark.parametrize(
    ("said", "last"),
    [
        ("37.0.0 image missing", NO_IMAGE),
        ("37.0.0 write refused", "Writing 'boot_b' FAILED (remote: 'Write failed')"),
        (
            "37.0.3 download refused",
            "Sending 'boot_b' (292 KB) FAILED (remote: 'Write failed')",
        ),
        ("37.0.3 image missing", NO_IMAGE),
        ("37.0.3 write refused", "Writing 'boot_b' FAILED (remote: 'Write failed')"),
    ],
)
def test_fastboot_stops_at_a_failure(
    monkeypatch: pytest.MonkeyPatch, said: str, last: str
) -> None:
    code, output = FASTBOOT_SAID[said]
    ran(monkeypatch, output, code=code)
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    with pytest.raises(FatalError) as stopped:
        real.fastboot("flash", "boot_b", "x")
    assert stopped.value.message == (
        "Cannoli fastboot failed; no further writes attempted: " + last
    )


def test_fastboot_that_died_before_it_answered_names_no_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def died(arguments: list[str], **_options: object) -> subprocess.CompletedProcess:
        raise subprocess.TimeoutExpired(arguments, 180)

    monkeypatch.setattr(cannoli.subprocess, "run", died)
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    with pytest.raises(FatalError) as stopped:
        real.fastboot("flash", "boot_b", "x")
    assert (
        stopped.value.message == "Cannoli fastboot failed; no further writes attempted"
    )


def test_fastboot_that_said_nothing_names_no_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran(monkeypatch, b"", code=1)
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    with pytest.raises(FatalError) as stopped:
        real.fastboot("flash", "boot_b", "x")
    assert (
        stopped.value.message == "Cannoli fastboot failed; no further writes attempted"
    )


def test_fastboot_whose_last_line_is_long_keeps_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran(monkeypatch, b"fastboot: error: " + b"y" * 600, code=1)
    real = REAL_TRANSPORT.__new__(REAL_TRANSPORT)
    real.recovery, real.target = Echo(None), []
    with pytest.raises(FatalError) as stopped:
        real.fastboot("flash", "boot_b", "x")
    said = stopped.value.message
    assert said.endswith("y" * 500)
    assert "fastboot: error" not in said
    assert len(said) < 600


def test_fit_version_reads_what_a_configuration_declares() -> None:
    def image(version: bytes | None) -> bytes:
        tree = FitTree()
        tree.begin("")
        tree.begin("images")
        tree.begin("kernel-1")
        tree.prop("data", b"the TEE")
        tree.end()
        tree.end()
        tree.begin("configurations")
        tree.begin("conf-1")
        if version is not None:
            tree.prop("anti-rollback-version", version)
        tree.end()
        tree.end()
        tree.end()
        return tree.image()

    assert cannoli.fit_version(image((2).to_bytes(4, "big"))) == 2
    assert cannoli.fit_version(image((0x102).to_bytes(4, "big"))) == 0x102
    # As a volume holds it, in a space larger than the image
    assert cannoli.fit_version(image(b"\0\0\0\2") + bytes(4096)) == 2
    # A FIT that declares none, no FIT, and nothing like one
    assert cannoli.fit_version(image(None)) is None
    assert cannoli.fit_version(b"") is None
    assert cannoli.fit_version(FIT) is None
    assert cannoli.fit_version(FIT + bytes(0x1000)) is None
    assert cannoli.fit_version(b"hsqs" + bytes(0x1000)) is None


@pytest.mark.usefixtures("rig", "parts", "newer")
@pytest.mark.parametrize(
    argnames=("forced", "force"), argvalues=[(True, True), (False, False)]
)
def test_force_answers_the_first_run_question(
    *,
    force: bool,
    forced: bool,
    monkeypatch: pytest.MonkeyPatch,
    newer: pathlib.Path,
    tmp_path: pathlib.Path,
) -> None:
    repacking(monkeypatch, tmp_path)
    handed: list[bool] = []
    monkeypatch.setattr(cannoli, "confirm", lambda *, force, **_: handed.append(force))
    monkeypatch.setattr(cannoli.SESSION, "no_wait", forced)
    echo = cannoli.Recovery()
    boot = (newer / "boot.img").read_bytes()
    echo.holds["boot_a"] = boot
    cannoli.stage_root()
    # --force is what lets a run with no one to ask write 8888
    assert handed == [force]
    assert echo.holds["boot_a"] == boot


def test_in_recovery_the_state_tells_a_2022_unit_from_an_8349_one(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    assert cannoli.state() == State.UNLOCKED_TWRP
    echo.actions.clear()
    echo.firmware = "2022"
    assert cannoli.state() == State.UNLOCKED_TWRP  # read once per run, then remembered
    cannoli.STALE.clear()
    assert cannoli.state() == State.STALE_TWRP
    assert echo.actions.count("check") == 2


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_layers_made_for_more_than_one_build_stop_before_the_echo_is_touched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    layer(tmp_path, "first")
    layer(tmp_path, "second", build="8888")
    monkeypatch.setattr(
        cannoli.ARGUMENTS,
        "overlays",
        (tmp_path / "first.zip", tmp_path / "second.zip"),
        raising=False,
    )
    echo = cannoli.Recovery()
    with pytest.raises(FatalError, match="made for more than one build: 8349, 8888"):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.actions == []


def test_loader_version_reads_the_bootloader_s_own_record() -> None:
    # The records a bootloader's header holds, where 8349's hold them: the header, then
    # four, the last of type 8 carrying the version in bits 4 to 11 of its value
    records = (
        (0x4000, 0x38, 0),
        (0x4038, 0xC, 1),
        (0x4044, 0x64, 7),
        (0x40A8, 0x14, 2),
    )

    def bootloader(version: int) -> bytes:
        image = bytearray(0x4200)
        for at, size, kind in (*records, (0x40BC, 0x30, 8)):
            image[at : at + 8] = b"MMM\x01" + struct.pack("<HH", size, kind)
        image[0x40C4:0x40C8] = struct.pack("<I", (version << 4) | 0xF | 0xA000)
        return bytes(image)

    assert cannoli.loader_version(bootloader(1)) == 1
    assert cannoli.loader_version(bootloader(2)) == 2
    # Erased, empty, cut off before its record, and a record of another type
    assert cannoli.loader_version(bytes([0xFF]) * 0x4200) is None
    assert cannoli.loader_version(bytes(0x4200)) is None
    assert cannoli.loader_version(bootloader(1)[:0x40C0]) is None
    only_other_types = bytearray(bootloader(1))
    only_other_types[0x40C2:0x40C4] = struct.pack("<H", 9)
    assert cannoli.loader_version(bytes(only_other_types)) is None


@pytest.mark.usefixtures("rig", "parts")
def test_nothing_is_compared_where_a_table_names_no_volumes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A third NAND Echo's module may name no volume its bootloader checks, and no raw
    # partition: the check is then no read at all
    monkeypatch.setattr(cannoli, "ROLLBACK", {})
    monkeypatch.setattr(cannoli, "BRHGPTLK", ())
    echo = cannoli.Recovery()
    echo.holds["tee1"] = FIT + b"3 a TEE no survey has read"
    cannoli.admitted(
        build=declaration.DEFAULT_BUILD, parts=cannoli.Parts(kept()), recovery=echo
    )
    assert echo.actions == []


@pytest.mark.usefixtures("rig")
def test_one_listing_of_twrp_is_not_taken_as_a_missing_driver(
    *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", "win32")
    Clock(monkeypatch)
    echo = deaf(monkeypatch, answers=5, usb=lambda: [CANNOLI_TWRP])
    REAL_WAIT(echo)
    said = capsys.readouterr().out
    assert "This run goes on by itself" not in said


@pytest.mark.usefixtures("rig")
def test_ram_gives_up_when_the_bootloader_never_answers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    order = loader_that(monkeypatch, answers=cannoli.BL2_ROUNDS + 1)
    real, _ = ram_rig(
        monkeypatch, tmp_path, product="cannoli", serialno=SERIAL, tty=False
    )
    with pytest.raises(FatalError, match=cannoli.NO_PRELOADER):
        real.ram(tmp_path / "access.img", "cannoli")
    assert order.count("listen") == cannoli.BL2_ROUNDS
    assert "upload" not in order
    assert not cannoli.PROGRESS.open  # closed, failed, and not left ticking


@pytest.mark.usefixtures("rig")
def test_ram_listens_again_when_the_bootloader_does_not_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    order = loader_that(monkeypatch, answers=cannoli.BL2_ROUNDS)
    real, _ = ram_rig(
        monkeypatch, tmp_path, product=declaration.BCB, serialno=SERIAL, tty=False
    )
    real.ram(tmp_path / "access.img", declaration.BCB)
    assert order.count("listen") == cannoli.BL2_ROUNDS
    assert order[-1] == "upload"


@pytest.mark.usefixtures("rig")
def test_ram_names_the_rules_when_the_bootloader_port_is_denied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    order = loader_that(monkeypatch, answers=1)

    def listen(_seconds: float = 45, *, ready: threading.Event | None = None) -> None:
        order.append("listen")
        assert ready is not None
        ready.set()
        port = "/dev/ttyACM0"
        raise cannoli.bl2.PortDeniedError(port)

    monkeypatch.setattr(cannoli.bl2, "listen", listen)
    monkeypatch.setattr(cannoli, "access_error", lambda *, advice: advice + "sg")
    real, _ = ram_rig(
        monkeypatch, tmp_path, product="cannoli", serialno=SERIAL, tty=False
    )
    with pytest.raises(FatalError) as caught:
        real.ram(tmp_path / "access.img", "cannoli")
    assert caught.value.message.startswith("this user cannot open /dev/ttyACM0")
    assert "contrib/73-cannoli.rules" in caught.value.message
    assert caught.value.message.endswith("also has:\n\nsg")
    assert order == ["listen"]
    assert not cannoli.PROGRESS.open


@pytest.mark.usefixtures("rig")
def test_ram_starts_listening_only_after_the_power_is_cut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    order = loader_that(monkeypatch, answers=1)
    real, echo = ram_rig(
        monkeypatch, tmp_path, product="cannoli", serialno=SERIAL, tty=True
    )
    asked: list[bool] = []

    def answer(*_: object) -> str:
        asked.append(cannoli.PROGRESS.open)
        order.append("power cut")
        return ""

    monkeypatch.setattr("builtins.input", answer)
    real.ram(tmp_path / "access.img", "cannoli")
    assert order == ["power cut", "listen", "upload"]
    # The power is asked for in the open, not under a progress line that ticks over the
    # prompt; the progress runs from there to the upload, and is closed after it
    assert asked == [False]
    assert not cannoli.PROGRESS.open
    assert real.target == ["-s", SERIAL]
    assert echo.serial == SERIAL


@pytest.mark.usefixtures("rig")
def test_ram_stops_before_writing_when_another_loader_answers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    loader_that(monkeypatch, answers=1)
    real, _ = ram_rig(
        monkeypatch, tmp_path, product="cannoli-bcb-9", serialno=SERIAL, tty=False
    )
    with pytest.raises(FatalError, match="Unexpected RAM loader"):
        real.ram(tmp_path / "access.img", "cannoli")


@pytest.mark.usefixtures("rig")
def test_ram_takes_the_bootloader_s_serial_over_the_one_adb_showed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    loader_that(monkeypatch, answers=1)
    real, echo = ram_rig(
        monkeypatch, tmp_path, product="cannoli", serialno=OTHER, tty=False
    )
    real.target = ["-s", SERIAL]
    real.ram(tmp_path / "access.img", "cannoli")
    assert echo.serial == OTHER
    assert real.target == ["-s", OTHER]


@pytest.mark.usefixtures("rig")
def test_ram_takes_the_checksum_before_it_listens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    order: list[object] = []
    real = cannoli.bl2.checksum

    def checksum(data: bytes) -> bytes:
        order.append("checksum")
        return real(data)

    def listen(_seconds: float = 45, *, ready: threading.Event | None = None) -> object:
        order.append("listen")
        assert ready is not None
        ready.set()
        return Port()

    def upload(_port: object, _data: bytes, *, expected: bytes) -> None:
        order.append(("upload", expected))

    for name, fake in (("checksum", checksum), ("listen", listen), ("upload", upload)):
        monkeypatch.setattr(cannoli.bl2, name, fake)
    transport, _ = ram_rig(
        monkeypatch, tmp_path, product="cannoli", serialno=SERIAL, tty=False
    )
    transport.ram(tmp_path / "access.img", "cannoli")
    assert order == ["checksum", "listen", ("upload", real(b"image"))]


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_restore_puts_8888_on_both_slots_from_8888_s_own_images(
    *,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    newer: pathlib.Path,
    parts: pathlib.Path,
    rig: tuple[Echo, Loader],
) -> None:
    echo, loader = rig
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8888")
    cannoli.stage_restore()
    assert cannoli.asked == ["put stock Fire OS 8888 back on both slots, TWRP gone"]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for slot in ("a", "b"):
        for kind in ("system", "boot", "uboot"):
            assert echo.holds[f"{kind}_{slot}"] == (newer / f"{kind}.img").read_bytes()
    # 8888's boot image goes on, not the 8349 one the unlock writes
    assert echo.holds["boot_a"] != (parts / "boot.img").read_bytes()
    assert "write stock 8888 to slot A" in capsys.readouterr().out
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


@pytest.mark.usefixtures("rig", "parts")
def test_restore_puts_the_otas_stock_images_back_on_both_slots(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path, rig: tuple[Echo, Loader]
) -> None:
    echo, loader = rig
    aimed(cannoli, monkeypatch, "stock")
    echo.holds.update({"boot_b": b"TWRP", "uboot_b": b"the rooted bootloader"})
    cannoli.stage_restore()
    assert cannoli.asked == ["put stock Fire OS 8349 back on both slots, TWRP gone"]
    # Slot A first: a run that stops while slot B is written leaves a Dot booting stock
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for slot in ("a", "b"):
        for kind in ("system", "boot", "uboot"):
            assert echo.holds[f"{kind}_{slot}"] == (parts / f"{kind}.img").read_bytes()
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


def test_restore_refuses_a_dot_with_no_system_b_before_anything_is_written(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    volumes = {
        name: volume for name, volume in Echo.volumes().items() if name != "system_b"
    }
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(FatalError, match="no system_b volume"):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize(
    argnames=("build", "asked"),
    argvalues=[
        (
            declaration.DEFAULT_BUILD,
            "put stock Fire OS 8349 back on both slots, TWRP gone",
        ),
        ("8888", "put stock Fire OS 8888 back on both slots, TWRP gone"),
    ],
)
def test_restoring_stock_through_the_loader_asks_to_put_stock_back(
    *, asked: str, build: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value=build)
    cannoli.stage_loader()
    assert cannoli.asked == [asked]


@pytest.mark.parametrize(
    ("connected", "said", "fastboot", "expected"),
    [
        ("", {}, False, State.NONE),
        ("unauthorized", {}, False, State.STOCK_BOOTED),
        ("device", {"getprop sys.boot_completed": "1"}, False, State.STOCK_BOOTED),
        ("device", {}, False, State.BOOTED),
        ("", {}, True, State.LOADER),
        (
            "device",
            {
                "getprop ro.adb.secure": "0",
                "getprop ro.product.device": "cannoli",
                "id -u": "0",
            },
            False,
            State.UNLOCKED_BOOTED,
        ),
        (
            "device",
            {
                "getprop ro.adb.secure": "1",
                "getprop ro.product.device": "cannoli",
                "id -u": "0",
            },
            False,
            State.UNLOCKED_BOOTED,
        ),
    ],
)
def test_state_names_what_the_echo_is_doing(
    monkeypatch: pytest.MonkeyPatch,
    *,
    connected: str,
    expected: State,
    fastboot: bool,
    said: dict[str, str],
) -> None:
    monkeypatch.setattr(cannoli, "adb_state", lambda: connected)
    monkeypatch.setattr(cannoli, "in_fastboot", lambda: fastboot)
    monkeypatch.setattr(
        cannoli, "adb_shell", lambda *, command, **_: said.get(command, "")
    )
    assert cannoli.state() == expected


@pytest.mark.usefixtures("rig", "parts")
def test_stock_makes_its_ram_loaders_from_the_default_build_s_uboot(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path
) -> None:
    # The loaders' patches were made for 8349's U-Boot alone, and a build before 8149
    # ships another. So the loader that selects slot A at the end is the default
    # build's, whatever build is put back, and it is made before anything is written:
    # made from 7577's own, the run stopped after the bootloader had been written.
    older = beside("7577", parts, monkeypatch, own=("uboot.img",))
    echo = cannoli.Recovery()
    seen: list[pathlib.Path] = []

    def loaders_of(given: cannoli.Parts, _size: int) -> dict[str, bytes]:
        seen.append(given.image("uboot"))
        echo.actions.append("loaders")
        return {"select-a": b""}

    monkeypatch.setattr(cannoli, "loaders_of", loaders_of)
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="7577")
    cannoli.stage_restore()
    assert seen == [parts / "uboot.img"]
    writes = [
        index for index, each in enumerate(echo.actions) if each[:1] == ("write",)
    ]
    assert writes
    assert echo.actions.index("loaders") < writes[0]
    # What is put back is 7577's own, its U-Boot included
    assert echo.holds["uboot_a"] == (older / "uboot.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts")
def test_stock_refuses_a_build_whose_firmware_declares_less_than_the_echo_s(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The eFuse is raised to whatever has run on a Dot, so a TEE it has run that
    # declares 3 has it refuse every TEE firebreak lists, each of which declares 2
    echo = cannoli.Recovery()
    echo.holds["tee1"] = FIT + b"3 a TEE no survey has read"
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8349's TEE declares anti-rollback version 2, below the 3 this"
            r" Echo's firmware already runs, so its eFuse would refuse it. Nothing was"
            r" written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()
    # The Echo's own TEE is left as it is, bootloader partitions included
    assert not any(action[:2] == ("write_raw", "brhgptlk_0") for action in echo.actions)


@pytest.mark.usefixtures("rig", "parts")
def test_stock_refuses_a_unit_missing_a_firmware_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A unit without a volume the build's firmware goes on stops with that said, and
    # nothing written, as the upgrade does, where a missing volume was a crash
    echo = cannoli.Recovery()
    volumes = Echo.volumes()
    del volumes["tee2"]
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(
        FatalError,
        match=r"This Dot has no tee2 volume, where Fire OS 8349's firmware is written",
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_stock_s_bootloader_question_says_a_write_may_raise_the_efuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    for name in cannoli.BRHGPTLK:
        echo.holds[name] = b"NANDCFG!0 an older bootloader"
    aimed(cannoli, monkeypatch, "stock")
    cannoli.stage_restore()
    # The bootloader is asked about on its own, after the slots
    assert cannoli.asked[0] == "put stock Fire OS 8349 back on both slots, TWRP gone"
    assert cannoli.asked[1].endswith(
        "which may be one-way: this Echo's bootloader declares a lower anti-rollback"
        " version than the build's, or none firebreak can read, and the build's burns"
        " the eFuse up to its own when it first starts"
    )


@pytest.mark.usefixtures("rig", "parts")
def test_stock_says_which_kinds_it_may_raise_the_efuse_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Dot's U-Boot declares 1 and the build's 2: writing it may be one-way, and
    # the question says so for that kind alone
    echo = cannoli.Recovery()
    echo.holds["uboot_a"] = echo.holds["uboot_b"] = FIT + b"1 an older U-Boot"
    aimed(cannoli, monkeypatch, "stock")
    cannoli.stage_restore()
    assert cannoli.asked == [
        (
            "put stock Fire OS 8349 back on both slots, TWRP gone, which may be"
            " one-way: this Echo's U-Boot declares a lower anti-rollback version than"
            " the build's, or none firebreak can read, and the first boot of the"
            " build's burns the eFuse up to it"
        )
    ]


@pytest.mark.usefixtures("rig", "parts")
def test_stock_writes_an_older_build_s_own_firmware_beside_its_slots(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path
) -> None:
    # 7577's TEE and SCP are its own; its MCUPM is 8349's, which the Echo already holds
    older = beside("7577", parts, monkeypatch, own=("tee1.img", "tee2.img", "scp.img"))
    echo = cannoli.Recovery()
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="7577")
    cannoli.stage_restore()
    assert cannoli.asked == [
        (
            "put stock Fire OS 7577 back on both slots with its TEE, SCP and MCUPM"
            " where they differ, TWRP gone"
        )
    ]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "scp_a",
        "scp_b",
        "tee1",
        "tee2",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    assert echo.holds["tee1"] == (older / "tee1.img").read_bytes()
    assert echo.holds["tee2"] == (older / "tee2.img").read_bytes()
    assert echo.holds["scp_a"] == (older / "scp.img").read_bytes()
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()


def test_the_asks_tell_of_the_soldered_cable_not_a_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "title", lambda: "Echo Dot (5th Generation)")
    assert "soldered cable" in route.usb_ask(device=declaration.CANNOLI)
    assert route.waiting_line(device=declaration.CANNOLI) == ""
    assert "fastboot mode" in route.unlock_ask(device=BISCUIT)


def test_the_bootloader_of_another_build_is_asked_for_by_its_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(cannoli, monkeypatch, "stock")
    assert (
        cannoli.bootloader_write(build=declaration.DEFAULT_BUILD) == cannoli.BOOTLOADER
    )
    assert (
        cannoli.bootloader_write(build="7577")
        == "write the 7577 bootloader, four volumes"
    )


def test_the_builds_rooted_in_place_are_those_that_ship_the_unlock_s_firmware() -> None:
    # Read from the pins: every build from 8149 on ships 8349's firmware, and no build
    # before it does, as its U-Boot is another's
    builds = BUILDS[declaration.CANNOLI]
    assert [build for build in builds if cannoli.same_firmware(build=build)] == [
        "8149",
        "8338",
        "8344",
        "8349",
        "8888",
    ]


@pytest.mark.usefixtures("rig")
def test_the_first_write_question_names_the_build_a_layer_is_made_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # The first question comes before TWRP is in slot B, and it is there that the user
    # first learns which Fire OS build the Echo will come out on
    layer(tmp_path, "port", build="8888")
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (tmp_path / "port.zip",), raising=False
    )
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    cannoli.stage_loader()
    assert cannoli.asked == [
        cannoli.FIRST_WRITE + " 8888, the build a layer is made for"
    ]


def test_the_launch_firmware_is_cannoli_s_reading_alone(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # One factory unit's four volumes, as PR #1 sent them, and no other Echo's table
    # has a reading
    assert (
        cannoli.nand().launch
        == cannoli.LAUNCH
        == {
            "mcupm_a": (
                122880,
                "34a6616b9c8c80ec8351d64214b9910dae78865c39cd379515a415ea9ae3ee60",
            ),
            "scp_a": (
                1028096,
                "79332b506f031418d0db06f31ad809be21a022d97833047ca2a05f4c588b5fa5",
            ),
            "tee1": (
                647168,
                "05d4f64defb7bc528bc69945acab41f4974ee0fb6d4fc8e54b8e561584ce2296",
            ),
            "tee2": (
                647168,
                "05d4f64defb7bc528bc69945acab41f4974ee0fb6d4fc8e54b8e561584ce2296",
            ),
        }
    )
    assert brownie.nand(build=DEFAULT_BUILDS[brownie.BROWNIE]).launch == {}
    assert cheesecake.nand(build=DEFAULT_BUILDS[cheesecake.CHEESECAKE]).launch == {}
    assert laser.NAND.launch == {}
    echo, _ = rig
    echo.firmware = "2022"
    assert cannoli.launch_firmware(echo)
    echo.firmware = "7577"
    assert not cannoli.launch_firmware(echo)
    # The same volumes on an Echo whose table has no reading name no firmware
    echo.firmware = "2022"
    monkeypatch.setattr(
        name="target",
        target=cannoli.ARGUMENTS,
        value=TARGETS[brownie.BROWNIE]["fireos6"],
    )
    assert not cannoli.launch_firmware(echo)


@pytest.mark.usefixtures("rig", "parts")
def test_the_layers_given_are_baked_into_the_image_in_the_order_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    first, second = layer(tmp_path, "first"), layer(tmp_path, "second")
    monkeypatch.setattr(
        cannoli.ARGUMENTS,
        "overlays",
        (tmp_path / "first.zip", tmp_path / "second.zip"),
        raising=False,
    )
    cannoli.stage_root()
    assert repacked[0]["overlays"] == (first, second)
    assert echo.holds["system_a"] == BUILT


@pytest.mark.usefixtures("rig")
def test_the_loader_stage_asks_nothing_more_after_an_upgrade_was_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A rooted Dot on an older build was asked whether its build is put in place, in
    # words that name TWRP's write to slot B too
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    monkeypatch.setattr(name="upgrade_confirmed", target=cannoli.SESSION, value=True)
    cannoli.stage_loader()
    assert cannoli.asked == []
    assert cannoli.Transport(None).actions[0] == ("ram", "access", "cannoli")


@pytest.mark.usefixtures("rig")
def test_the_loader_stage_writes_slot_b_up_to_its_reboot_and_waits_for_twrp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited: list[str] = []
    monkeypatch.setattr(
        cannoli, "wait_recovery", lambda _recovery: waited.append("yes")
    )
    loader = cannoli.Transport(None)
    echo = cannoli.Recovery()
    cannoli.stage_loader()
    assert cannoli.asked == [cannoli.FIRST_WRITE]
    assert loader.actions == [
        ("ram", "access", "cannoli"),
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "flash", "boot_b", str(cannoli.MADE / "boot_b.img")),
        ("fastboot", "flash", "uboot_b", str(cannoli.MADE / "uboot_b.img")),
        ("ram", "select-b", declaration.BCB),
        ("fastboot", "reboot"),
    ]
    assert waited == ["yes"]
    assert echo.actions == []


def test_the_plan_names_what_is_written_in_the_order_it_is_written() -> None:
    plan = declaration.BL2_CANNOLI_V1_0_0.plan
    kinds = [type(step).__name__ for step in plan]
    assert kinds == [
        "LoadRam",
        "LoadRam",
        "FastbootFlash",
        "FastbootFlash",
        "LoadRam",
        "Reboot",
        "Upgrade",
        "Backup",
        "Repack",
        "Write",
        "Write",
        "Write",
        "LoadRam",
        "Reboot",
    ]
    first = plan[: kinds.index("Reboot") + 1]
    assert [getattr(step, "image", None) for step in first] == [
        "access",
        "select-a",
        "boot_b",
        "uboot_b",
        "select-b",
        None,
    ]
    assert [step.image for step in plan if isinstance(step, Write)] == [
        "system_a",
        "boot_a",
        "uboot_a",
    ]


def test_the_prebuilt_pieces_are_pinned_by_hash_and_size_and_sit_on_releases() -> None:
    unlock = declaration.BL2_CANNOLI_V1_0_0
    for download in (unlock.source, *unlock.files.values()):
        assert len(download.sha256) == 64
        assert download.size > 0
        assert "/releases/download/" in download.url
        assert download.url.startswith("https://github.com/Gamer92000/")
    assert unlock.source is declaration.RECOVERY
    assert set(unlock.files) == {"adbd", "tools", "ubivol"}
    assert unlock.name == "bl2-cannoli-v1.0.0"
    assert unlock.requires <= declaration.CANNOLI.features
    # 8888's init.fosflags.sh is 8349's, so its stock system starts with adb off too
    assert declaration.CONFIG.adb_off_builds == set(declaration.CONFIG.builds)


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_the_recovery_is_made_from_the_unlock_s_build_however_stock_was_aimed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # `stock 8888` on a Dot that is not in TWRP installs TWRP first: around 8349's
    # kernel, the one that has run, and not around 8888's.
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8888")
    kernel = (kept() / "boot.img").read_bytes()
    (kept() / "boot.img").unlink()
    asked: list[str] = []
    packed: dict[str, bytes] = {}

    def download(*, build: str, **_: object) -> pathlib.Path:
        asked.append(build)
        return tmp_path / "ota.bin"

    def extract(*, work: pathlib.Path, **_: object) -> None:
        (work / "boot.img").write_bytes(kernel)

    def recovery(boot: bytes, *_: bytes, **_options: object) -> bytes:
        packed["boot"] = boot
        return b""

    monkeypatch.setattr(cannoli.updates, "download", download)
    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(cannoli, "unpack", lambda **_: tmp_path)
    monkeypatch.setattr(cannoli.cannoli_build, "recovery", recovery)
    for name in ("ramdisk-recovery.img", "libminuitwrp.so"):
        (tmp_path / name).write_bytes(b"")
    REAL_MADE(unlock=declaration.BL2_CANNOLI_V1_0_0)
    assert asked == [declaration.DEFAULT_BUILD]
    assert packed == {"boot": kernel}


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_backs_up_repacks_writes_slot_a_and_selects_it(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    loader = cannoli.Transport(None)
    echo.holds["boot_b"] = b"twrp"
    before = echo.remote_digest(Echo.volumes()["boot_b"])
    cannoli.stage_root()
    assert repacked == [
        {
            "daemon": tmp_path / "adbd" / "adbd",
            "key": fireos.adb_key(),
            "nand": cannoli.nand(),
            "overlays": (),
            "recovery": echo,
            "stock": parts / "system.img",
            "tools": tmp_path / "tools",
        }
    ]
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    # The built image is saved with the made ones, and goes to the Echo with its files
    # for recovery's kernel to read back.
    assert (cannoli.MADE / "system_a.img").read_bytes() == BUILT
    assert ("write", "system_a", "system_a.img", CHECKS) in echo.actions
    assert ("write", "boot_a", "boot.img", None) in echo.actions
    assert ("helper", "ubivol.img") in echo.actions
    label = "bl2-cannoli-v1.0.0 " + declaration.RECOVERY.sha256[:12]
    assert ("backup", f"cannoli-{SERIAL}", label) in echo.actions
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]
    assert before == hashlib.sha256(b"twrp").hexdigest()


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_the_root_stage_keeps_8888_asking_first_because_no_dot_has_run_it(
    monkeypatch: pytest.MonkeyPatch,
    newer: pathlib.Path,
    parts: pathlib.Path,
    rig: tuple[Echo, Loader],
    tmp_path: pathlib.Path,
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    echo, _ = rig
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8888 is not yet verified on hardware for the Echo Dot "
            "(5th Generation), so firebreak asks before it writes one"
        )
    ]
    # The rooted system is made from 8888's own, and its stock boot image goes back on
    assert repacked[0]["stock"] == newer / "system.img"
    assert echo.holds["system_a"] == BUILT
    assert echo.holds["boot_a"] == (newer / "boot.img").read_bytes()
    assert echo.holds["boot_a"] != (parts / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_leaves_adb_open_with_insecure_adb(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    monkeypatch.setattr(name="insecure_adb", target=cannoli.ARGUMENTS, value=True)
    fireos.HOST_KEY.unlink()  # no key is read: the run needs none
    cannoli.Recovery().holds["boot_b"] = b"twrp"
    cannoli.stage_root()
    assert repacked[0]["key"] is None


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_refuses_a_unit_that_still_needs_the_upgrade() -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    with pytest.raises(FatalError, match="needs the 8349 upgrade first"):
        cannoli.stage_root()
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_refuses_firmware_the_echo_s_efuse_would_refuse() -> None:
    # The unlock writes the build's bootloader where the Echo's differs, so it reads
    # what the Echo's firmware declares first, as stock and the upgrade do
    echo = cannoli.Recovery()
    echo.holds["tee2"] = FIT + b"3 a TEE no survey has read"
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8349's TEE declares anti-rollback version 2, below the 3 this"
            r" Echo's firmware already runs"
        ),
    ):
        cannoli.stage_root()
    assert cannoli.asked == []
    assert not echo.written()


def test_the_route_tables_cannoli_like_any_other_device() -> None:
    unlock = declaration.BL2_CANNOLI_V1_0_0
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(route, monkeypatch, "fireos6")
        table = route.stages()
        assert set(table) == {
            State.LOADER,
            State.NONE,
            State.STALE_TWRP,
            State.STOCK_BOOTED,
            State.UNLOCKED_BOOTED,
            State.UNLOCKED_TWRP,
        }
        assert table[State.UNLOCKED_BOOTED] is table[State.NONE]
        assert table[State.NONE].passes == route.INTO_TWRP
        assert table[State.NONE].needs == (declaration.RECOVERY, route.ota_build)
        assert table[State.STALE_TWRP].needs == (
            route.ota_build,
            unlock.files["ubivol"],
        )
        assert table[State.UNLOCKED_TWRP].needs == (
            route.ota_build,
            unlock.files["adbd"],
            unlock.files["tools"],
            unlock.files["ubivol"],
        )
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_root
        assert table[State.UNLOCKED_TWRP].then == State.UNLOCKED_BOOTED
        assert table[State.STALE_TWRP].run is cannoli.stage_upgrade
        assert table[State.NONE].run is cannoli.stage_loader
        aimed(route, monkeypatch, "stock")
        table = route.stages()
        assert set(table) == {
            State.LOADER,
            State.NONE,
            State.STALE_TWRP,
            State.STOCK_BOOTED,
            State.UNLOCKED_BOOTED,
            State.UNLOCKED_TWRP,
        }
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_restore
        assert table[State.UNLOCKED_TWRP].then == State.STOCK_BOOTED
        assert table[State.UNLOCKED_BOOTED].run is cannoli.stage_loader


def test_the_surveyed_boot_images_are_the_survey_s() -> None:
    # `firebreak survey` read these out of Amazon's own OTAs; docs/devices.md has them.
    survey = pathlib.Path(declaration.__file__).with_name("cannoli-partitions.csv")
    with survey.open(newline="") as source:
        rows = {(row["build"], row["partition"]): row for row in csv.DictReader(source)}
    builds = BUILDS[declaration.CANNOLI]
    assert set(cannoli.BOOT) == {label.removeprefix("Fire OS 6 ") for label, _ in rows}
    for build, (size, checksum) in cannoli.BOOT.items():
        row = rows[f"Fire OS 6 {build}", "boot"]
        assert (int(row["bytes"]), row["sha256"]) == (size, checksum), build
    # No two builds share a boot image, so the image names one build
    images = list(cannoli.BOOT.values())
    assert len(set(images)) == len(images)
    # What firebreak lists, it roots by that same image
    assert {build: cannoli.BOOT[build] for build in builds} == {
        build: cannoli.STOCK[build]["boot_a"] for build in builds
    }
    # Every build the survey read is listed, so none is left that a Dot could hold
    # and firebreak could not put back
    assert set(cannoli.BOOT) == set(builds)


def test_the_tables_of_another_build_are_kept_apart_from_the_unlock_s() -> None:
    own, other = cannoli.nand(), cannoli.nand(build="8888")
    # Each build's images are kept in a directory of their own, so that one build's
    # never stands in for another's
    assert own.parts == cannoli.PARTS.with_name(
        f"cannoli-parts-{declaration.DEFAULT_BUILD}"
    )
    assert other.parts == cannoli.PARTS.with_name("cannoli-parts-8888")
    assert other.stock is cannoli.STOCK["8888"]
    assert dataclasses.replace(other, parts=own.parts, stock=own.stock) == own


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_the_unlock_reads_the_build_slot_a_holds_by_its_boot_image(
    monkeypatch: pytest.MonkeyPatch, newer: pathlib.Path, parts: pathlib.Path
) -> None:
    echo = cannoli.Recovery()
    real, reads = echo.remote_digest, []
    small = (parts / "boot.img").stat().st_size
    large = (newer / "boot.img").stat().st_size

    def remote_digest(volume: ubi.Volume, size: int | None = None) -> str:
        reads.append((volume.name, size))
        return real(volume, size)

    monkeypatch.setattr(echo, "remote_digest", remote_digest)
    assert cannoli.installed_build(echo) == declaration.DEFAULT_BUILD
    # The largest size is read first, so a longer image is never taken for a shorter
    assert reads == [("boot_a", large), ("boot_a", small)]
    reads.clear()
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    assert cannoli.installed_build(echo) == "8888"
    # One read for each size of boot image among the surveyed builds, not one a build
    assert reads == [("boot_a", large)]
    reads.clear()
    echo.holds["boot_a"] = b"another build's boot image"
    assert cannoli.installed_build(echo) is None
    assert reads == [("boot_a", large), ("boot_a", small)]


@pytest.mark.usefixtures("rig", "parts")
def test_the_upgrade_asks_about_the_efuse_before_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    asked: list[str] = []

    def declining(**_: object) -> None:
        asked.append(cannoli.EFUSE)
        raise FatalError(message="declined")

    monkeypatch.setattr(cannoli, "confirm", declining)
    with pytest.raises(FatalError, match="declined"):
        cannoli.stage_upgrade()
    assert asked == [cannoli.EFUSE]
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts", "newer")
def test_the_upgrade_brings_a_stale_unit_to_8349_however_stock_was_aimed(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    original = echo.write

    def write(
        volume: ubi.Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        original(volume, image, squashfs)
        if volume.name in cannoli.PREREQUISITES:
            echo.firmware = "8349"

    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8888")
    monkeypatch.setattr(echo, "write", write)
    cannoli.STALE[SERIAL] = True
    cannoli.stage_upgrade()
    assert cannoli.asked == [cannoli.EFUSE]
    # The firmware it brings the unit to is 8349's, down to its boot image and system
    assert echo.holds["boot_a"] == (parts / "boot.img").read_bytes()
    assert echo.holds["system_a"] == (parts / "system.img").read_bytes()


@pytest.mark.usefixtures("rig", "parts")
@pytest.mark.parametrize(
    "other", [(name,) for name in cannoli.LAUNCH] + [tuple(cannoli.LAUNCH)]
)
def test_the_upgrade_names_no_firmware_where_not_all_four_volumes_match(
    monkeypatch: pytest.MonkeyPatch, other: tuple[str, ...]
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    read = echo.remote_digest

    def declining(**_: object) -> None:
        raise FatalError(message="declined")

    def remote_digest(volume: ubi.Volume, size: int | None = None) -> str:
        return "0" * 64 if volume.name in other else read(volume, size)

    said: list[str] = []
    monkeypatch.setattr(echo, "remote_digest", remote_digest)
    monkeypatch.setattr(cannoli, "confirm", declining)
    monkeypatch.setattr(cannoli, "say", lambda *, text: said.append(text))
    with pytest.raises(FatalError, match="declined"):
        cannoli.stage_upgrade()
    assert cannoli.LAUNCH_HELD not in said
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_the_upgrade_names_the_launch_firmware_before_it_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    original = echo.write

    def write(
        volume: ubi.Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        original(volume, image, squashfs)
        if volume.name in cannoli.PREREQUISITES:
            echo.firmware = "8349"

    seen: list[str] = []
    monkeypatch.setattr(echo, "write", write)
    monkeypatch.setattr(cannoli, "say", lambda *, text: seen.append(text))
    monkeypatch.setattr(cannoli, "confirm", lambda *, what, **_: seen.append(what))
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    # Known by its four volumes, and stale as every unit before 8349 is
    assert cannoli.launch_firmware(echo)
    assert cannoli.state() == State.STALE_TWRP
    cannoli.stage_upgrade()
    assert seen[1:3] == [cannoli.LAUNCH_HELD, cannoli.EFUSE]
    assert echo.written() == list(cannoli.UPGRADE_ORDER)


@pytest.mark.usefixtures("rig", "parts")
def test_the_upgrade_refuses_a_unit_missing_a_volume_before_it_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    volumes = Echo.volumes()
    del volumes["tee2"]
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    with pytest.raises(FatalError, match="upgrade volumes are missing"):
        cannoli.stage_upgrade()
    assert cannoli.asked == []


@pytest.mark.usefixtures("rig", "parts")
def test_the_upgrade_refuses_newer_firmware_before_it_asks_about_the_efuse() -> None:
    # A unit whose TEE is past 8349's is not one the upgrade is for: 8349's TEE would
    # be refused on the first boot, so nothing is written and nothing is asked
    echo = cannoli.Recovery()
    echo.firmware = "later"
    echo.holds["tee1"] = FIT + b"3 a TEE no survey has read"
    with pytest.raises(
        FatalError,
        match="Fire OS 8349's TEE declares anti-rollback version 2, below the 3",
    ):
        cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig", "parts")
def test_the_upgrade_writes_nine_volumes_in_order_then_only_the_bootloader_that_differs(
    monkeypatch: pytest.MonkeyPatch, parts: pathlib.Path
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    echo.holds.update(dict.fromkeys(cannoli.BRHGPTLK, b"the launch bootloader"))
    echo.holds["brhgptlk_1"] = (parts / "brhgptlk_1.img").read_bytes()
    original = echo.write

    def write(
        volume: ubi.Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        original(volume, image, squashfs)
        if volume.name in cannoli.PREREQUISITES:
            echo.firmware = "8349"  # once written, the protected volumes read as 8349's

    monkeypatch.setattr(echo, "write", write)
    cannoli.STALE[SERIAL] = True
    cannoli.stage_upgrade()
    assert cannoli.asked == [cannoli.EFUSE]
    assert echo.written() == [
        *cannoli.UPGRADE_ORDER,
        "brhgptlk_0",
        "brhgptlk_2",
        "brhgptlk_3",
    ]
    assert ("helper", "ubivol.img") in echo.actions
    assert ("unmounted", frozenset(cannoli.UPGRADE_PARTS)) in echo.actions
    assert ("dump_image", "brhgptlk_0") in echo.actions
    assert SERIAL not in cannoli.STALE


def test_the_volumes_the_bootloader_checks_are_the_upgrade_s() -> None:
    # By what holds them, the volumes whose images the bootloader checks against the
    # eFuse, and whose version is read off an Echo before firmware is written
    assert cannoli.nand().rollback == {
        "MCUPM": ("mcupm_a", "mcupm_b"),
        "SCP": ("scp_a", "scp_b"),
        "TEE": ("tee1", "tee2"),
        "U-Boot": ("uboot_a", "uboot_b"),
    }
    # Each kind's image is one the upgrade writes; the U-Boot's also goes to slot B,
    # with the slots' images
    for names in cannoli.ROLLBACK.values():
        assert names[0] in cannoli.UPGRADE_ORDER
        assert cannoli.ROLLBACK["U-Boot"][1] == "uboot_b"
    # Brownie's bootloader checks a TEE and a U-Boot. The route writes no TEE and no
    # bootloader there, so the U-Boot's volumes alone are compared, and no raw partition
    assert brownie.NAND.rollback == {"U-Boot": ("uboot_a", "uboot_b")}
    assert brownie.NAND.bootloader == ()


@pytest.mark.usefixtures("rig")
def test_the_wait_reads_the_usb_list_no_oftener_than_every_ten_seconds(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    Clock(monkeypatch)
    reads = []

    def listed() -> list[identify.UsbDevice]:
        reads.append(1)
        return []

    echo = deaf(monkeypatch, usb=listed)
    with pytest.raises(FatalError, match="sees nothing from the Echo on USB"):
        REAL_WAIT(echo)
    assert len(reads) == cannoli.RECOVERY_WAIT // cannoli.USB_CHECK


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_adopts_the_one_recovery_that_answers_by_another_serial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    real_check = echo.check
    checks = 0

    def check() -> None:
        nonlocal checks
        checks += 1
        if checks == 1:
            raise FatalError(message=cannoli.ADB_FAILED)
        real_check()

    monkeypatch.setattr(echo, "check", check)
    monkeypatch.setattr(
        cannoli,
        "devices",
        lambda **_: f"List of devices attached\n{OTHER}\trecovery\n",
    )
    monkeypatch.setattr(cannoli.time, "sleep", lambda _seconds: None)
    REAL_WAIT(echo)
    assert echo.serial == OTHER
    assert echo.adb == ["adb", "-s", OTHER]


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_listed_where_no_driver_is_needed_names_adb_instead(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", "darwin")
    Clock(monkeypatch)
    echo = deaf(monkeypatch, usb=lambda: [CANNOLI_TWRP])
    with pytest.raises(FatalError) as caught:
        REAL_WAIT(echo)
    assert caught.value.message == (
        "TWRP is running in slot B and is on USB as 18d1:d001, Cannoli-TWRP, but adb"
        " does not see it. Run `adb kill-server`, which starts adb again. Nothing is"
        " written while the Echo waits, so it is safe left as it is. "
        + again()
        + " It carries on from TWRP."
    )


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_names_the_driver_when_windows_lists_it_and_adb_does_not(
    *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", "win32")
    Clock(monkeypatch)
    echo = deaf(monkeypatch, usb=lambda: [PHONE, CANNOLI_TWRP])
    with pytest.raises(FatalError) as caught:
        REAL_WAIT(echo)
    assert caught.value.message == (
        "TWRP is running in slot B and is on USB as 18d1:d001, Cannoli-TWRP, but adb"
        " does not see it. Windows has no driver adb can use for it. Where it has"
        " none at all, Device Manager has it under Other devices, not as an Amazon"
        " device. Give it the driver you gave the fastboot: Update driver, Browse my"
        " computer, Let me pick, then Android ADB Interface or Android Bootloader"
        " Interface. Nothing is written while the Echo waits, so it is safe left as"
        " it"
        f" is. {again()} It carries on from TWRP."
    )
    said = " ".join(capsys.readouterr().out.split())
    assert said.count("This run goes on by itself") == 1


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize(
    argnames=("platform", "driver"),
    argvalues=[("darwin", False), ("linux", False), ("win32", True)],
)
def test_waiting_for_twrp_says_what_the_ring_shows_and_what_twrp_is_on_usb(
    *,
    capsys: pytest.CaptureFixture[str],
    driver: bool,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    monkeypatch.setattr(cannoli.sys, "platform", platform)
    REAL_WAIT(cannoli.Recovery())
    said = " ".join(capsys.readouterr().out.split())
    assert "Its ring keeps turning for as long as TWRP runs" in said
    assert "no sign of a boot loop" in said
    assert (
        "TWRP is on USB as 18d1:d001, Cannoli-TWRP, which is not an Amazon device"
        in said
    )
    assert ("Windows can need a driver for it" in said) is driver


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_that_did_not_start_says_what_is_on_usb_instead(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    Clock(monkeypatch)
    echo = deaf(monkeypatch, usb=lambda: [PHONE, FASTBOOT])
    with pytest.raises(FatalError) as caught:
        REAL_WAIT(echo)
    assert caught.value.message == (
        "TWRP did not answer within 3 minutes, and this computer sees the Echo on USB"
        " as 1949:0660, and not as TWRP, so the recovery did not start. Nothing has"
        f" been written to slot A. Keep slot B selected and run {this_command()} again,"
        " which restarts into TWRP. If it fails the same way, docs/troubleshooting.md"
        " has more."
    )


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_that_is_nowhere_on_usb_says_so_and_to_stay_in_slot_b(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    Clock(monkeypatch)
    echo = deaf(monkeypatch, usb=lambda: [PHONE])
    with pytest.raises(FatalError) as caught:
        REAL_WAIT(echo)
    assert caught.value.message == (
        "TWRP did not answer within 3 minutes, and this computer sees nothing from the"
        " Echo on USB, so the recovery did not start, or started without its USB:"
        " check the soldered wires and try another USB port. Nothing has been written"
        f" to slot A. Keep slot B selected and run {this_command()} again, which"
        " restarts into TWRP. If it fails the same way, docs/troubleshooting.md has"
        " more."
    )


@pytest.mark.usefixtures("rig", "parts")
def test_where_no_boot_image_was_surveyed_the_unlock_roots_the_target_s_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A third NAND Echo's module may survey no boot image: the build is then not read,
    # and every Echo gets the target's
    monkeypatch.setattr(cannoli, "BOOT", {})
    echo = cannoli.Recovery()
    assert cannoli.installed_build(echo) is None
    assert cannoli.rooted_build(echo) == declaration.DEFAULT_BUILD
    assert cannoli.asked == []
