from __future__ import annotations

import argparse
import csv
import dataclasses
import gzip
import hashlib
import json
import lzma
import os
import pathlib
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import types
import zipfile
from typing import TYPE_CHECKING

import pytest
from conftest import FIT_KEY, NEEDS_SH, FitTree, fit_image, pss_sign
from test_cannoli_repack import (
    ENGINE,
    FLAGS,
    FSTAB,
    HEADER,
    OTAD,
    PROPS,
    directory,
    file,
)
from test_cannoli_repack import (
    Echo as Policy,
)

from firebreak import __main__ as main
from firebreak import cannoli, cannoli_build, fireos, overlay, route, squashfs, ubi
from firebreak import cannoli_repack as repack
from firebreak.devices import BUILDS, DEFAULT_BUILDS, LOADER_UNLOCKS, TARGETS
from firebreak.devices import brownie as declaration
from firebreak.devices.cannoli import CANNOLI, LoadRam
from firebreak.mediatek import fit
from firebreak.plugin import FastbootFlash, Nand, Write
from firebreak.states import State
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Callable

# What a trigger file reads while the kernel animates the ring.
AS_BOOT_ANIM = "none mmc0 timer [boot-anim]"
BUILT = b"the system image, built on the computer"
# the linker's zero padding before the exception vectors, which it aligns to 2048 bytes
CAVE = 0x151B8
CHECKS = {"init.rc": b"on early-init\n\nimport /init.firebreak.rc\n"}
FIT = b"\xd0\x0d\xfe\xed"
GET_BOOTMODE = 0x1BDC  # what stock asks five times in a boot
GPIO = 0x10005000  # the GPIO block, at the address stock's own device tree gives it
GRAPHICS = b"ELF" + b"headless memory graphics" + b" backend"
HOOK = 0x448A4  # where the slot loaders' hook and the recovery loader's live
HOOKED = "c565839bf0b35ea9010cc3b861dd9e6ba53af1a95effa8010920ffbb11ebdb06"
LOAD = b"ubi read 48000000 boot_b 010000;"
MADE = ("access", "boot_b", "select-a", "recovery-b", "uboot_a")
MARKER = b"brownie-rec-??\0"
OTHER = "BUILT-FOR-ANOTHER-DOT"
PAYLOAD = bytes(range(256)) * 8 + LOAD + bytes(range(256)) * 8


PATCHED = b"\x00\x00\x80\x52" + PAYLOAD[4:-2] + b"\x5f\xd6"


PIN = 0x10005010  # data in of pins 32 to 63: the GPIO block and 16 bytes a bank


# The payload of each loader the Echo has started, of those the route still ships.
# First, through firebreak's own upload: access as firebreak reseals it, 970752 bytes,
# SHA-256 24a1320d…, and select-a and select-b, 970752 bytes, SHA-256 d0c87f56… and
# 9df35b15…; select-b's table went when `recovery-b` took its command, as the test of
# that table tells. Next: recovery-b, from the RAM, and the Echo came up in TWRP; then
# root-a, written to the Echo's uboot_a by the route's own second stage, from which it
# booted rooted Fire OS: that payload is ROOTED below. The button hook on volume up was
# then run in a loader started in the RAM, with the button held: it answered 8, and
# stock's own boot mode 8 ran up to `Starting kernel ...`; and root-a with that hook was
# written to the Echo's uboot_a over fastboot, read back alike, and it booted rooted
# Fire OS from it with the button up and TWRP with volume up held, and, restarted out of
# that TWRP, rooted Fire OS again: that payload is HOOKED below.
RAN = {
    "access": "89253c6f5d4c529c8a3c13d9d76cf85879766b2c1858fb502d01f3bcb64821df",
    "recovery-b": "5fe95fc25f2c668f83486c8986804eaefb05cd5294def525c4a6895ce5247829",
    "select-a": "6dfb01891add4c14699932491ddf8c3a66554bc848ec14f1e3457081e9363c75",
}


# Taken before any fixture replaces them: the real things, for their own tests.
REAL_WAIT = cannoli.wait_recovery


RING = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"]


ROOT = pathlib.Path(__file__).resolve().parent.parent


# The root patches alone, which the Echo has started and booted rooted, and as root-a
# ships them, with the button hook on volume up on top, which the Echo has booted rooted
# from with the button up, and TWRP from with volume up held.
ROOTED = "003ab33f46f9e8d76b6a039c9f3bffa5b96891fac6f9b4369b2b04000a9cb519"


SERIAL = "TEST1234"


# a register's offset in the block, the bits of pin 40 to clear in it and those to set
SETTINGS = (
    (0x220, 0x7, 0),  # the mode: GPIO
    (0x150, 0x100, 0),  # the direction: input
    (0x470, 0, 0x1000),  # the input enabled
    (0x870, 0, 0x100),  # the pull on
    (0x910, 0x100, 0),  # and up
)


# slot B active and left untried, as stock's bcb write takes it
SLOT = b"bcb write 14 7 1 15 7 0\0"


STRINGS = 0xAF3A2  # the bcb long help, which the command table does not point to


TRIGGER = b"idme bootmode 3\0"  # stock U-Boot's own recovery trigger, for one boot


class Echo:
    # The Echo as recovery sees it: what it holds, and what firebreak did to it.

    # Brownie's volumes, in the order its own init.nand.ubi.rc symlinks them.
    @staticmethod
    def volumes() -> dict[str, ubi.Volume]:
        names = (
            "uboot_a",
            "uboot_b",
            "tee1",
            "tee2",
            "idme_nand",
            "persist",
            "misc",
            "boot_a",
            "boot_b",
            "system_a",
            "system_b",
            "cache",
            "userdata",
        )
        return {
            name: ubi.Volume(name, f"/dev/ubi0_{index}", 1500000, 2000000, 0)
            for index, name in enumerate(names)
        }

    def __init__(self, serial: str | None = SERIAL) -> None:
        self.adb = ["adb", *(["-s", serial] if serial else [])]
        self.actions: list[object] = []
        self.holds: dict[str, bytes] = {}
        self.named: list[str | None] = []  # the product firebreak addressed it by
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
        default = FIT + b"stock U-Boot" if volume.name.startswith("uboot") else b""
        return self.holds.get(volume.name, default)[:size]

    def raw_carries(self, partition: str, image: pathlib.Path) -> bool:
        self.actions.append(("dump_image", partition))
        return self.holds.get(partition, b"") == image.read_bytes()

    def remote_digest(self, volume: ubi.Volume, size: int | None = None) -> str:
        data = self.holds.get(volume.name, volume.name.encode())
        return hashlib.sha256(data[:size] if size is not None else data).hexdigest()

    def shell(self, command: str) -> str:
        self.actions.append(("shell", command))
        return ""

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
    # The Echo's bootloader, holding whatever image firebreak started in its RAM.

    @staticmethod
    def variable(name: str) -> str:
        return hex(declaration.NAND.limits[name.partition(":")[2]])

    def __init__(self) -> None:
        self.actions: list[object] = []

    def fastboot(self, *arguments: str, **_kwargs: int) -> str:
        self.actions.append(("fastboot", *arguments))
        return ""

    def ram(self, image: pathlib.Path, product: str) -> None:
        self.actions.append(("ram", image.stem, product))


# 8888's images beside the default build's: its boot image and its system are its own.
# It is surveyed, so the unlock can tell which build an Echo holds.
@pytest.fixture
def newer(monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader]) -> pathlib.Path:
    echo, _ = rig
    directory = beside("8888", declaration.NAND.parts, monkeypatch)
    # The Echo goes on holding the default build in slot A until a test gives it another
    assert echo.holds["boot_a"] != (directory / "boot.img").read_bytes()
    return directory


# The OTA's images, already read out, and the tables' pins set to them.
@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Echo, Loader]:
    # The Echo and its bootloader as fakes, aimed at rooted Fire OS, asked nothing.
    echo, loader = Echo(), Loader()
    asked: list[str] = []  # What firebreak asked to do, had it a user to ask.
    monkeypatch.setattr(cannoli, "asked", asked, raising=False)
    monkeypatch.setattr(cannoli, "confirm", lambda *, what, **_: asked.append(what))
    monkeypatch.setattr(
        cannoli,
        "Recovery",
        lambda _serial=None, **named: echo.named.append(named.get("product")) or echo,
    )
    monkeypatch.setattr(cannoli, "Transport", lambda _recovery: loader)
    monkeypatch.setattr(cannoli, "usb_serial", lambda: SERIAL)
    monkeypatch.setattr(cannoli, "in_fastboot", lambda: False)
    monkeypatch.setattr(cannoli, "STALE", {})
    made = tmp_path / "made"
    made.mkdir()
    for name in MADE:
        (made / f"{name}.img").write_bytes(name.encode())
    parts = tmp_path / "parts"
    parts.mkdir()
    for name in ("boot", "system", "uboot"):
        (parts / f"{name}.img").write_bytes(
            (b"hsqs" if name == "system" else FIT) + name.encode()
        )
    # The Echo holds the default build in slot A, which the survey names by its boot
    # image
    echo.holds["boot_a"] = (parts / "boot.img").read_bytes()
    boot = {declaration.BUILD: pinned(parts, "boot.img")}
    monkeypatch.setattr(declaration, "BOOT", boot)
    pins = {
        name: pinned(parts, image) for name, image in declaration.NAND.images.items()
    }
    monkeypatch.setattr(
        declaration,
        "NAND",
        dataclasses.replace(
            declaration.NAND, boot=boot, made=made, parts=parts, stock=pins
        ),
    )
    # What an image of this world declares to the anti-rollback check; the real reader
    # has its own tests
    monkeypatch.setattr(cannoli, "fit_version", declares)
    monkeypatch.setattr(cannoli, "made", lambda **_: cannoli.Made(made))
    monkeypatch.setattr(
        cannoli,
        "loaders_of",
        lambda _parts, _size: {"recovery-b": b"", "select-a": b""},
    )
    helper = tmp_path / "ubivol.img"
    helper.write_bytes(b"helper")
    monkeypatch.setattr(cannoli, "fetch", lambda **_: helper)
    files = declaration.BL2_BROWNIE_V1_0_0.files
    unpacked = {files["adbd"]: tmp_path / "adbd", files["tools"]: tmp_path / "tools"}
    monkeypatch.setattr(cannoli, "unpack", lambda *, download: unpacked[download])
    aimed(cannoli, monkeypatch, "fireos6")
    return echo, loader


@pytest.fixture
def stock(tmp_path: pathlib.Path) -> pathlib.Path:
    # Brownie's stock system image: the files firebreak edits, as stock has them.
    root = directory(
        ("default.prop", file(PROPS)),
        ("fstab.mt8512", file(FSTAB)),
        ("init.fosflags.sh", file(FLAGS)),
        ("init.mt851x_amazon.rc", file(OTAD)),
        ("init.rc", file(b"on early-init\n    write /proc 1\n")),
        ("sbin", directory(("adbd", file(b"stock adbd")))),
        ("sepolicy", file(HEADER + b"stock policy")),
        (
            "system",
            directory((
                "etc",
                directory(
                    ("hosts", file(b"127.0.0.1 localhost\n")),
                    (
                        "init",
                        directory(("on_demand_update_engine.rc", file(ENGINE))),
                    ),
                ),
            )),
        ),
    )
    path = tmp_path / "brownie-system.img"
    path.write_bytes(squashfs.write(root))
    return path


def aimed(module: object, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    # Point a module's ARGUMENTS at one of Brownie's targets, as a run of it is aimed.
    assert isinstance(module.ARGUMENTS, argparse.Namespace)
    arguments = module.ARGUMENTS
    target = TARGETS[declaration.BROWNIE][name]
    monkeypatch.setattr(name="target", target=arguments, value=target)
    # `stock` gets the device's default build where none is named, as `unlock` gets none
    given = DEFAULT_BUILDS[declaration.BROWNIE] if target.unlock is None else ""
    monkeypatch.setattr(name="build", target=arguments, value=given)


# Another build's images beside the default build's, in a directory of their own: its
# boot image and its system are its own, and its U-Boot is every build's.
def beside(
    build: str, parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    directory = declaration.NAND.parts.with_name(f"brownie-parts-{build}")
    directory.mkdir()
    for image, table in (
        ("boot.img", "BOOT"),
        ("system.img", "ROOTFS"),
        ("uboot.img", ""),
    ):
        data = (parts / image).read_bytes()
        if table:
            data = f"{build}'s ".encode() + data
            monkeypatch.setattr(
                declaration,
                table,
                {
                    **getattr(declaration, table),
                    build: (len(data), hashlib.sha256(data).hexdigest()),
                },
            )
        (directory / image).write_bytes(data)
    # The table the route reads carries the survey, which has grown by a build
    monkeypatch.setattr(
        declaration,
        "NAND",
        dataclasses.replace(declaration.NAND, boot=declaration.BOOT),
    )
    return directory


def boot_image(compression: bytes = b"gzip") -> bytes:
    # A stock boot FIT signed as Brownie's is: no signed node covers the ramdisk.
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
    tree.prop("compression", compression + b"\0")
    tree.begin("hash-1")
    tree.prop("algo", b"sha256\0")
    tree.prop("value", hashlib.sha256(b"the stock ramdisk").digest())
    tree.end()
    tree.end()
    tree.end()
    tree.begin("configurations")
    tree.prop("default", b"brownie-mt8512-nand\0")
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


# What an image of the fakes' world declares to the anti-rollback check: the digit
# after its magic where there is one, and otherwise what every surveyed image declares.
def declares(data: bytes) -> int | None:
    if data.startswith(FIT):
        first = data[len(FIT) : len(FIT) + 1]
        return int(first) if first.isdigit() else 1
    return None


def digest(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory() -> dict[str, ubi.Volume]:
    return {
        name: ubi.Volume(name, f"/dev/ubi0_{index}", 4, 100, 0)
        for index, name in enumerate(ubi.BACKUP_VOLUMES)
    }


def named(code: list[int], at: int, start: int) -> int:
    # The payload offset that the adrp at `code[at]`, with the add after it, names.
    adrp, add = code[at], code[at + 1]
    assert adrp >> 24 & 0x9F == 0x90, hex(adrp)
    assert add >> 24 == 0x91, hex(add)
    immediate = ((adrp >> 5 & 0x7FFFF) << 2) | (adrp >> 29 & 3)
    immediate -= 1 << 21 if immediate & 1 << 20 else 0
    return ((start + 4 * at) & ~0xFFF) + (immediate << 12) + (add >> 10 & 0xFFF)


# A layer made for `build`, with nothing in it, packed under `tmp_path`.
def packed(tmp_path: pathlib.Path, build: str) -> pathlib.Path:
    path = tmp_path / "demo.zip"
    with zipfile.ZipFile(path, "w") as zipped:
        zipped.writestr(
            "overlay.json",
            json.dumps({
                "build": build,
                "files": [],
                "format": 1,
                "imports": [],
                "name": "demo",
                "policy": [],
                "version": "1",
            }),
        )
    return path


def patch_tables(directory: pathlib.Path, **changes: object) -> Nand:
    # Brownie's tables with its four checked patch tables under `directory`.
    directory.mkdir()
    for name in declaration.NAND.recipes.values():
        (directory / (name + ".json")).write_text(
            json.dumps({
                "changes": [
                    {"new": "00008052", "offset": 0, "old": PAYLOAD[:4].hex()},
                    {
                        "new": "5fd6",
                        "offset": len(PAYLOAD) - 2,
                        "old": PAYLOAD[-2:].hex(),
                    },
                ],
                "image_size": 12288,
                "patched_payload_sha256": hashlib.sha256(PATCHED).hexdigest(),
                "stock_payload_sha256": hashlib.sha256(PAYLOAD).hexdigest(),
            })
        )
    return dataclasses.replace(declaration.NAND, assets=directory, **changes)


def pinned(directory: pathlib.Path, image: str) -> tuple[int, str]:
    return ((directory / image).stat().st_size, digest(directory / image))


def plays(
    ring: pathlib.Path,
    where: pathlib.Path,
    *arguments: str,
    seconds: float = 2.5,
    tmpdir: pathlib.Path | None = None,
    until: Callable[[], bool] | None = None,
) -> int | None:
    # Run the script on the ring of files for `seconds`, or until it ends: its status if
    # it did, None if not. What it says on the shell is left in `where`/shell, and its
    # log is looked for under `tmpdir` if that is given.
    with (where / "shell").open(
        "a"
    ) as shell:  # appended to: a test may run the script twice
        process = subprocess.Popen(
            ["sh", str(declaration.NAND.assets / "leds.sh"), *arguments],
            env={
                "LEDS": str(ring),
                "PATH": os.environ["PATH"],
                "TMPDIR": str(tmpdir or where),
            },
            start_new_session=True,
            stderr=shell,
            stdout=shell,
        )
        # With `until`, the script runs until the ring shows what it asks for, read
        # between two of its writes: a kill at a fixed time can land in one, and a
        # slow runner may not have got that far.
        deadline = time.monotonic() + (10 if until else seconds)
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return process.returncode
            if until is not None and until():
                break
            time.sleep(0.01)
        os.killpg(process.pid, signal.SIGKILL)  # the script and the sleep it is in
        process.wait()
        return None


def ramdisk(init: str = "init.recovery.mt8512.rc") -> bytes:
    def header(inode: int) -> bytes:
        return b"070701" + f"{inode:08x}".encode() + b"0" * 96

    entries = [
        (init, header(1), b"on init\n"),
        ("init.recovery.usb.rc", header(2), b"on boot\n"),
        ("prop.default", header(3), b"ro.adb.secure=1\n"),
        ("sbin/libminuitwrp.so", header(4), b"ELF, the build's own"),
        ("sbin/permissive.sh", header(5), b"#!/sbin/sh\nsetenforce 0\n"),
        ("TRAILER!!!", header(6), b""),
    ]
    return gzip.compress(cannoli_build.write_cpio(entries), mtime=0)


def reached(code: list[int], at: int, start: int) -> int:
    # The payload offset a bl at `code[at]` reaches.
    offset = code[at] & 0x3FFFFFF
    offset -= 1 << 26 if offset & 1 << 25 else 0
    return start + 4 * at + 4 * offset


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


def ring_of_files(path: pathlib.Path) -> pathlib.Path:
    # Twelve directories of files in place of the LEDs: what the script writes is what a
    # file then holds.
    for n in RING:
        led = path / f"lp5036:ledmod_{n}"
        led.mkdir(parents=True)
        for name in ("trigger", "brightness", "red", "green", "blue"):
            (led / name).write_text(AS_BOOT_ANIM + "\n" if name == "trigger" else "0\n")
    return path


def shown(ring: pathlib.Path, name: str) -> list[str]:
    return [(ring / f"lp5036:ledmod_{n}" / name).read_text().strip() for n in RING]


def signed(value: int, bits: int) -> int:
    # A branch's immediate of `bits` bits, as the signed count of instructions it is.
    return value - (1 << bits) if value & 1 << bits - 1 else value


def test_8888_is_asked_about_until_an_echo_has_run_it(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # No Echo has run rooted 8888, so the unlock says so before it writes it
    repacking(monkeypatch, tmp_path)
    newer = beside("8888", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8888 is not yet verified on hardware for the Echo Dot "
            "(4th Generation), so firebreak asks before it writes one"
        )
    ]
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["boot_a"] == (newer / "boot.img").read_bytes()


def test_8888_is_not_asked_about_once_an_echo_has_run_it(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    repacking(monkeypatch, tmp_path)
    builds = BUILDS[declaration.BROWNIE]
    monkeypatch.setitem(
        builds, "8888", dataclasses.replace(builds["8888"], verified=True)
    )
    newer = beside("8888", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (newer / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.holds["boot_a"] == (newer / "boot.img").read_bytes()


def test_a_backup_names_brownie_and_suits_no_other_echo(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read(*_args: object, **kwargs: object) -> types.SimpleNamespace:
        kwargs["stdout"].write(b"data")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", read)
    recovery = ubi.Recovery(SERIAL, product="brownie")
    monkeypatch.setattr(
        recovery, "remote_digest", lambda _: hashlib.sha256(b"data").hexdigest()
    )
    saved = tmp_path / "backup"
    assert recovery.backup(saved, inventory(), "label")["product"] == "brownie"
    with pytest.raises(FatalError, match="Backup belongs to a different device"):
        ubi.load_backup(saved, SERIAL, "label")
    assert ubi.load_backup(saved, SERIAL, "label", product="brownie") == {
        "bundle": "label",
        "format": 1,
        "product": "brownie",
        "serial": SERIAL,
        "volumes": {
            name: {"sha256": hashlib.sha256(b"data").hexdigest(), "size": 4}
            for name in ubi.BACKUP_VOLUMES
        },
    }


def test_a_build_firebreak_does_not_know_stops_before_slot_a_is_written(
    rig: tuple[Echo, Loader],
) -> None:
    echo, _ = rig
    echo.holds["boot_a"] = b"the boot image of a build no survey has read"
    # The way back is this Echo's own guide, not Cannoli's
    with pytest.raises(
        FatalError, match="a Fire OS build firebreak does not know"
    ) as stopped:
        cannoli.stage_root()
    assert "TWRP is in slot B: docs/brownie.md says how" in stopped.value.message
    assert cannoli.asked == []
    assert not echo.written()


def test_a_layer_made_for_another_build_is_put_on_the_echo(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # An Echo on 8349 and a layer made for 8149: it is put on rooted 8149 with the
    # layer in it, and asked first, since no Echo has run rooted 8149
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", declaration.NAND.parts, monkeypatch)
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (packed(tmp_path, "8149"),), raising=False
    )
    echo, _ = rig
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8149 is not yet verified on hardware for the Echo Dot "
            "(4th Generation), so firebreak asks before it writes one"
        )
    ]
    assert repacked[0]["overlays"][0].build == "8149"
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()


def test_a_layer_may_be_baked_into_brownie(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layer = packed(tmp_path, declaration.BUILD)
    monkeypatch.setattr(
        name="argv",
        target=sys,
        value=["firebreak", "unlock", "--device", "brownie", "--overlay", str(layer)],
    )
    options = main.parsed()
    assert options.device == "brownie"
    assert options.target is None


def test_a_loader_signed_under_another_key_than_brownie_s_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    tables = patch_tables(tmp_path / "assets")  # the key Brownie's BL2 verifies under
    with pytest.raises(FatalError, match="Resealing changed the Brownie loader"):
        cannoli_build.loaders(fit_image(PAYLOAD), 0, nand=tables)


@NEEDS_SH
def test_a_look_or_a_colour_that_is_not_one_leaves_the_ring_alone(
    tmp_path: pathlib.Path,
) -> None:
    ring = ring_of_files(tmp_path / "leds")
    assert plays(ring, tmp_path, "blink", seconds=5) == 1
    assert plays(ring, tmp_path, "fill", "orange", seconds=5) == 1
    assert shown(ring, "trigger") == [AS_BOOT_ANIM] * 12
    said = "Unknown look: blink. Give fill, breathe, pulse, chase or off.\n"
    said += "Not a colour: orange. Give red,green,blue.\n"
    assert (
        tmp_path / "brownie-leds.log"
    ).read_text() == said  # under init the log is all there is
    assert (tmp_path / "shell").read_text() == said  # by hand, the shell gets it too


def test_a_ramdisk_with_cannoli_s_init_file_is_not_packed() -> None:
    with pytest.raises(FatalError, match="not one this route packs"):
        cannoli_build.recovery(
            boot_image(),
            ramdisk("init.recovery.mt8519.rc"),
            GRAPHICS,
            declaration.NAND,
        )


def test_a_recovery_image_over_brownie_s_stock_one_stops() -> None:
    small = dataclasses.replace(declaration.NAND, boot_limit=0)
    with pytest.raises(FatalError, match="exceeds its volume"):
        cannoli_build.recovery(boot_image(), ramdisk(), GRAPHICS, small)


def test_a_recovery_loader_started_in_the_ram_has_no_size_to_name(
    tmp_path: pathlib.Path,
) -> None:
    # Brownie's recovery loader embeds no command: `load` is empty, and nothing is
    # looked for or written into the loader, whatever size the recovery image came to.
    tables = patch_tables(tmp_path / "assets", key=FIT_KEY, load=b"")
    made = cannoli_build.loaders(fit_image(PAYLOAD), 0xABCDEF, nand=tables)
    assert fit.Fit(made["recovery-b"]).prop(fit.IMAGE, "data") == PATCHED
    assert LOAD in made["recovery-b"]  # the payload is left as its table made it


@NEEDS_SH
def test_a_shell_of_adbd_with_no_directory_to_log_in_still_takes_the_ring_over(
    tmp_path: pathlib.Path,
) -> None:
    # Read in TWRP: adbd gives its shells TMPDIR=/data/local/tmp, which recovery does
    # not have, and the script died at its log on the Echo.
    ring = ring_of_files(tmp_path / "leds")
    said = "Unknown look: blink. Give fill, breathe, pulse, chase or off.\n"
    missing = tmp_path / "missing"
    assert plays(ring, tmp_path, "blink", seconds=5, tmpdir=missing) == 1
    assert (tmp_path / "shell").read_text() == said  # said once, on the shell
    plays(
        ring,
        tmp_path,
        tmpdir=missing,
        until=lambda: (
            shown(ring, "trigger") == ["none"] * 12
            and "255" in shown(ring, "brightness")
        ),
    )
    assert shown(ring, "trigger") == ["none"] * 12
    assert "255" in shown(ring, "brightness")
    assert not missing.exists()
    assert not (tmp_path / "brownie-leds.log").exists()


@pytest.mark.usefixtures("rig")
def test_a_u_boot_declaring_more_than_the_build_s_stops_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The bootloader refuses a U-Boot that declares less than the eFuse's version, so
    # the build's is not written over one that declares more
    echo = cannoli.Recovery()
    echo.holds["uboot_a"] = FIT + b"2 a U-Boot no survey has read"
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8349's U-Boot declares anti-rollback version 1, below the 2 this"
            r" Echo's firmware already runs, so its eFuse would refuse it. Nothing was"
            r" written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


def test_a_unit_is_never_stale_so_nothing_is_upgraded(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    assert cannoli.state() == State.UNLOCKED_TWRP
    assert cannoli.stale(echo) is False
    cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert echo.written() == []


@NEEDS_SH
def test_an_echo_with_no_such_ring_has_nothing_to_show(tmp_path: pathlib.Path) -> None:
    (tmp_path / "leds").mkdir()
    assert plays(tmp_path / "leds", tmp_path, seconds=5) == 0


@pytest.mark.usefixtures("rig", "newer")
def test_an_older_listed_build_is_rooted_in_place_asking_first(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # 8149 is listed and ships the U-Boot of every build, so it is rooted where it
    # stands, from its own system and with its own boot image. The one Echo the route
    # ran on was on 8149 and got rooted 8349, as every Echo did before; no Echo has
    # run rooted 8149, so that is asked first
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (older / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [
        (
            "rooted Fire OS 6 8149 is not yet verified on hardware for the Echo Dot "
            "(4th Generation), so firebreak asks before it writes one"
        )
    ]
    assert repacked[0]["stock"] == older / "system.img"
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["system_a"] == BUILT
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "newer")
def test_an_ota_part_of_another_build_is_refused_by_the_build_s_own_pins() -> None:
    # 8888's boot image is not 8349's: a run that asks for 8349 stops on it.
    tables = declaration.nand(build="8888")
    with pytest.raises(FatalError) as stopped:
        cannoli.verify_parts(
            cannoli.Parts(tables.parts, tables.images), declaration.BUILD
        )
    assert stopped.value.message == (
        "OTA part differs from the pinned 8349 image: boot.img"
    )
    cannoli.verify_parts(cannoli.Parts(tables.parts, tables.images), "8888")


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize("name", ["boot", "system", "uboot"])
def test_an_ota_part_that_is_not_the_pinned_8349_one_is_refused(name: str) -> None:
    (declaration.NAND.parts / f"{name}.img").write_bytes(FIT + b"another image")
    parts = cannoli.Parts(declaration.NAND.parts, declaration.NAND.images)
    with pytest.raises(FatalError, match="differs from the pinned 8349 image"):
        cannoli.verify_parts(parts, declaration.BUILD)


def test_cannoli_keeps_its_own_tables() -> None:
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(name="target", target=route.ARGUMENTS, value="")
        assert cannoli.nand().product == "cannoli"
        monkeypatch.setattr(
            name="target", target=route.ARGUMENTS, value=TARGETS[CANNOLI]["fireos6"]
        )
        assert cannoli.nand() == cannoli.nand()
        assert cannoli.nand().prerequisites
        assert State.STALE_TWRP in route.stages()


@pytest.mark.usefixtures("rig")
def test_declared_reads_the_highest_u_boot_version_off_the_echo() -> None:
    echo = cannoli.Recovery()
    echo.holds |= {
        "uboot_a": FIT + b"the U-Boot",
        "uboot_b": FIT + b"3 a U-Boot no survey has read",
    }
    volumes = echo.volumes()
    assert cannoli.declared(echo) == {"U-Boot": 3}
    # Each volume as far as it is used
    assert ("head", "uboot_a", volumes["uboot_a"].used) in echo.actions
    assert ("head", "uboot_b", volumes["uboot_b"].used) in echo.actions
    # A volume being updated, or holding nothing firebreak can read, is not compared,
    # and no raw partition is read: the route writes no bootloader
    echo.actions.clear()
    echo.holds["uboot_b"] = b"erased"
    volumes["uboot_a"] = dataclasses.replace(volumes["uboot_a"], updating=1)
    echo.volumes = lambda: volumes
    assert cannoli.declared(echo) == {}
    assert not any(action[:2] == ("head", "uboot_a") for action in echo.actions)
    assert not any(action[:1] == ("raw_head",) for action in echo.actions)


def test_every_build_ships_the_uboot_and_tee_the_route_leaves_alone() -> None:
    # Read in TWRP: the Echo carries Fire OS 6 8149, whose boot and system images are
    # not 8349's, and it started the 8349 kernel in TWRP. The route writes 8349's system
    # and boot image to slot A, and no U-Boot or TEE, which holds on an Echo of any
    # build only if every build ships the same ones.
    with (ROOT / "firebreak/devices/brownie-partitions.csv").open() as source:
        rows = list(csv.reader(source))
    builds: dict[str, dict[str, str]] = {}
    for _device, _model, build, partition, _bytes, checksum in rows[1:]:
        builds.setdefault(build, {})[partition] = checksum
    assert len(builds) == 6
    newest = builds["Fire OS 6 8349"]
    for build, images in builds.items():
        for partition in ("uboot", "tee1", "tee2"):
            assert images[partition] == newest[partition], (build, partition)
    older = builds["Fire OS 6 8149"]
    assert older["boot"] != newest["boot"]
    assert older["system"] != newest["system"]


def test_every_listed_build_is_one_a_layer_may_be_made_for() -> None:
    # What a layer may name is what `unlock` roots where it stands: all six here, where
    # Cannoli's are those from 8149 on
    port = overlay.Overlay("port", "1", "6562", (), (), (), {})
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        for build in BUILDS[declaration.BROWNIE]:
            given = (dataclasses.replace(port, build=build),)
            assert cannoli.layer_build(device=declaration.BROWNIE, given=given) == build


def test_every_listed_build_is_rooted_where_it_stands() -> None:
    # Each of the six ships the U-Boot of the default build, so the loaders fit each:
    # 6562 too, where Cannoli's 6562 has another U-Boot and gets rooted 8349
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        builds = BUILDS[declaration.BROWNIE]
        assert [build for build in builds if cannoli.same_firmware(build=build)] == [
            "6562",
            "8149",
            "8338",
            "8344",
            "8349",
            "8888",
        ]


def test_every_stock_build_is_pinned_and_its_ota_is_named_for_brownie_and_it() -> None:
    builds = BUILDS[declaration.BROWNIE]
    assert set(declaration.BOOT) == set(declaration.ROOTFS) == set(builds)
    # The six OTAs ftvdb lists
    assert set(builds) == {"6562", "8149", "8338", "8344", "8349", "8888"}
    for build, download in builds.items():
        assert download.name.startswith("update-kindle-brownie_mt8512_nand-NS")
        assert f"_user_{build}_" in download.name
    # Restored to and unlocked from on an Echo: the default build alone
    assert [build for build, ota in builds.items() if ota.verified] == [
        declaration.BUILD
    ]
    for build in builds:
        table = declaration.nand(build=build)
        # One U-Boot in every build; each its own boot image and system
        assert table.stock["uboot_a"] == declaration.NAND.stock["uboot_a"]
        assert table.stock["boot_a"] == declaration.BOOT[build]
        assert table.stock["system_a"] == declaration.ROOTFS[build]
        assert table.parts.name == f"brownie-parts-{build}"


@pytest.mark.usefixtures("rig", "newer")
def test_extracted_reads_another_build_s_images_out_of_its_ota(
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
    # The default build's images, kept beside them, are neither read nor written
    assert asked == ["8888"]
    assert filled == [newer]


@pytest.mark.usefixtures("rig")
def test_extracted_reads_boot_system_and_uboot_out_of_the_ota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (declaration.NAND.parts / "uboot.img").unlink()
    seen: list[tuple[str, ...]] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        seen.append(wanted)
        for name in wanted:
            (work / f"{name}.img").write_bytes(
                (b"hsqs" if name == "system" else FIT) + name.encode()
            )

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(
        cannoli.updates, "download", lambda **_: declaration.NAND.parts / "ota.bin"
    )
    found = cannoli.extracted()
    assert found.image("uboot_a") == declaration.NAND.parts / "uboot.img"
    assert seen == [("boot", "system", "uboot")]


def test_recovery_answers_for_brownie_and_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recovery = ubi.Recovery(SERIAL, product="brownie")
    responses = {
        "cat /proc/cmdline": "root=/dev/ram0",
        "getprop ro.product.device": "brownie",
        "getprop ro.twrp.version": "3.7.0_9-0",
        "id -u": "0",
    }
    monkeypatch.setattr(recovery, "command", lambda *_a, **_k: b"recovery")
    monkeypatch.setattr(recovery, "shell", lambda command: responses[command])
    recovery.check()
    responses["getprop ro.product.device"] = "cannoli"
    with pytest.raises(FatalError, match="Recovery is not Brownie"):
        recovery.check()
    monkeypatch.setattr(recovery, "command", lambda *_a, **_k: b"device")
    with pytest.raises(FatalError, match="Boot Brownie slot B TWRP first"):
        recovery.check()

    def fails(*_args: object, **_kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(subprocess, "run", fails)
    real = ubi.Recovery(SERIAL, product="brownie")
    with pytest.raises(FatalError) as stopped:
        real.command("get-state")
    assert stopped.value.message == f"Brownie {ubi.FAILED}"
    assert f"Cannoli {ubi.FAILED}" == cannoli.ADB_FAILED


@pytest.mark.parametrize("declared", [b"gzip", b"none"])
def test_recovery_is_packed_with_lzma_however_stock_labels_its_own_ramdisk(
    declared: bytes,
) -> None:
    stock = fit.Fit(boot_image(compression=declared))
    built = cannoli_build.recovery(
        boot_image(compression=declared), ramdisk(), GRAPHICS, declaration.NAND
    )
    assert len(built) % 4096 == 0
    assert len(built) <= declaration.NAND.boot_limit
    final = fit.Fit(built)
    assert final.signed_stream(fit.SIGNATURE) == stock.signed_stream(fit.SIGNATURE)
    assert final.prop("/configurations", "default") == declaration.NAND.recovery_config
    assert final.prop(cannoli_build.RAMDISK, "compression") == b"none\0"
    compressed = final.prop(cannoli_build.RAMDISK, "data")
    assert compressed[:3] == b"\x5d\0\0"
    assert (
        final.prop(cannoli_build.RAMDISK + "/hash-1", "value")
        == hashlib.sha256(compressed).digest()
    )
    assets = declaration.NAND.assets
    entries = {
        name: data
        for name, _, data in cannoli_build.read_cpio(
            lzma.decompress(compressed, format=lzma.FORMAT_ALONE)
        )
    }
    assert entries["init.recovery.mt8512.rc"] == b"\n"
    assert entries["init.recovery.usb.rc"] == (assets / "usb.rc").read_bytes()
    assert entries["sbin/brownie-usb-bind.sh"] == (assets / "bind.sh").read_bytes()
    assert entries["sbin/brownie-leds.sh"] == (assets / "leds.sh").read_bytes()
    assert entries["sbin/libminuitwrp.so"] == GRAPHICS
    assert entries["prop.default"] == (
        b"ro.adb.secure=1\n\nro.adb.secure=0\nro.twrp.headless=1\n"
    )


@pytest.mark.usefixtures("rig", "newer")
def test_stock_puts_another_listed_build_back_from_its_own_images(
    newer: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    echo = cannoli.Recovery()
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8888")
    cannoli.stage_restore()
    # Every build ships one U-Boot, so no firmware is asked about
    assert cannoli.asked == [cannoli.stock_write(build="8888")]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for slot in "ab":
        for kind in ("boot", "system", "uboot"):
            assert echo.holds[f"{kind}_{slot}"] == (newer / f"{kind}.img").read_bytes()


def test_the_asset_names_are_brownie_s() -> None:
    usb = (declaration.NAND.assets / "usb.rc").read_bytes()
    assert usb.count(b"${ro.serialno}") == 1
    assert usb.count(b"Brownie-TWRP") == 1
    assert usb.count(b"brownie-usb-bind") == 3  # started, named as a service, bound
    assert (
        usb.count(b"brownie-leds") == 3
    )  # started, named as a service, and its script
    assert b"cannoli" not in usb.lower()
    for script, log in (
        ("bind.sh", "brownie-usb.log"),
        ("leds.sh", "brownie-leds.log"),
    ):
        held = declaration.NAND.assets / script
        assert held.read_bytes().startswith(b"#!/sbin/sh\n")
        text = held.read_text()
        assert log in text
        assert "cannoli" not in text.lower()


def test_the_button_hook_assembles_from_its_source() -> None:
    source = declaration.NAND.assets / "uboot_button.S"
    text = source.read_text()
    assert f".equ STOCK, 0x{GET_BOOTMODE:x}" in text
    assert f".equ HOOK, 0x{CAVE:x}" in text
    if not (shutil.which("llvm-mc") and shutil.which("llvm-objcopy")):
        pytest.skip("llvm-mc and llvm-objcopy are not installed")
    with tempfile.TemporaryDirectory() as directory:
        obj, binary = (
            pathlib.Path(directory) / name for name in ("hook.o", "hook.bin")
        )
        subprocess.run(
            [
                "llvm-mc",
                "-triple=aarch64",
                "-filetype=obj",
                "-o",
                str(obj),
                str(source),
            ],
            check=True,
        )
        subprocess.run(
            [
                "llvm-objcopy",
                "-O",
                "binary",
                "--only-section=.text",
                str(obj),
                str(binary),
            ],
            check=True,
        )
        assembled = binary.read_bytes()
    root = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    entry, hook = (bytes.fromhex(change["new"]) for change in root["changes"][2:])
    # Assembled at the payload's own offsets: nothing before get_bootmode, its branch,
    # nothing again, then the hook where it is planted, to the last word of its table of
    # settings, which is zero and is left to the padding.
    assert assembled[:GET_BOOTMODE] == bytes(GET_BOOTMODE)
    assert assembled[GET_BOOTMODE : GET_BOOTMODE + 4] == entry
    assert assembled[GET_BOOTMODE + 4 : CAVE] == bytes(CAVE - GET_BOOTMODE - 4)
    assert assembled[CAVE:-4] == hook
    assert assembled[-4:] == bytes(4)


@NEEDS_SH
def test_the_default_look_takes_the_ring_over_and_leaves_it_lit(
    tmp_path: pathlib.Path,
) -> None:
    ring = ring_of_files(tmp_path / "leds")
    lit = ["255"] * 12
    # a look lasts as long as recovery does
    assert plays(ring, tmp_path, until=lambda: shown(ring, "brightness") == lit) is None
    assert shown(ring, "trigger") == ["none"] * 12
    assert shown(ring, "brightness") == ["255"] * 12
    assert shown(ring, "red") == ["255"] * 12
    assert shown(ring, "green") == ["127"] * 12
    assert shown(ring, "blue") == ["0"] * 12


def test_the_device_is_the_echo_dot_of_2020_on_mt8512() -> None:
    assert declaration.BROWNIE.models == {"AEOBN"}
    assert declaration.BROWNIE.name == declaration.BROWNIE.product == "brownie"
    assert declaration.BROWNIE.title == "Echo Dot (4th Generation)"
    assert declaration.BROWNIE.twrp_models == {"Brownie-TWRP", "omni_brownie"}
    assert declaration.BL2_BROWNIE_V1_0_0.requires <= declaration.BROWNIE.features
    assert "USB loader" in declaration.BROWNIE.short_gesture
    assert "12 V" in declaration.BROWNIE.short_gesture
    assert declaration.BROWNIE in LOADER_UNLOCKS
    assert declaration.BROWNIE in main.DEVICES.values()


def test_the_help_says_brownie_s_route_has_run_on_one_echo() -> None:
    guides = main.target_help().split("commands for the Echo Dot (4th Generation):")
    assert len(guides) == 2
    block = " ".join(guides[1].split("commands for ")[0].split())
    assert "Not runnable yet" not in block
    assert "It has run on one Echo." in block
    assert "12 V" in block


def test_the_loader_patch_tables_are_brownie_s_to_have(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aimed(cannoli, monkeypatch, "fireos6")
    monkeypatch.setattr(
        declaration,
        "NAND",
        dataclasses.replace(declaration.NAND, assets=tmp_path / "nowhere"),
    )
    parts = tmp_path / "parts"
    parts.mkdir()
    (parts / "uboot.img").write_bytes(fit_image(PAYLOAD))
    with pytest.raises(
        FatalError,
        match=re.escape(
            "Firebreak has no Brownie patches for the access loader yet; see"
            " docs/brownie.md"
        ),
    ):
        cannoli.loaders_of(cannoli.Parts(parts, declaration.NAND.images), 0)


def test_the_loader_stage_stops_before_flashing_where_a_volume_size_differs(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        Loader,
        "variable",
        staticmethod(
            lambda name: hex(0xE9000 if "uboot" in name else declaration.BOOT_VOLUME)
        ),
    )
    echo, loader = rig
    with pytest.raises(FatalError, match="Unexpected Brownie B partition size"):
        cannoli.stage_loader()
    assert cannoli.asked == [cannoli.FIRST_WRITE]
    assert echo.named == ["brownie"]
    assert loader.actions == [("ram", "access", "brownie")]


def test_the_loader_stage_writes_slot_b_when_the_loader_reports_the_surveyed_sizes(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    cannoli.stage_loader()
    echo, loader = rig
    made = declaration.NAND.made
    assert cannoli.asked == [cannoli.FIRST_WRITE]
    assert echo.named == ["brownie"]
    assert loader.actions == [
        ("ram", "access", "brownie"),
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "flash", "boot_b", str(made / "boot_b.img")),
        ("ram", "recovery-b", declaration.REC),
        ("fastboot", "reboot"),
    ]


def test_the_loaders_are_brownie_s_four_and_none_is_written_to_uboot_b(
    tmp_path: pathlib.Path,
) -> None:
    made = cannoli_build.loaders(
        fit_image(PAYLOAD),
        0xABCDEF,
        nand=patch_tables(tmp_path / "assets", key=FIT_KEY),
    )
    # access and select-a for the RAM, the rooted bootloader for uboot_a, and the
    # recovery loader, which is started in the RAM too: the Echo left unrun what was
    # written to its uboot_b.
    assert sorted(made) == ["access", "recovery-b", "select-a", "uboot_a"]
    for data in made.values():
        final = fit.Fit(data)
        assert final.prop(fit.IMAGE, "data") == PATCHED
        assert fit.verifies(final, FIT_KEY)  # the key the table gives
        assert len(data) == 12288
    # Cannoli keeps its five: its recovery loader is written to uboot_b and embeds a
    # command.
    assert set(cannoli_build.RECIPES) == {
        "access",
        "select-a",
        "select-b",
        "uboot_a",
        "uboot_b",
    }
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(name="target", target=route.ARGUMENTS, value="")
        assert cannoli.nand().recipes is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            ["backup", "--device", "brownie"],
            "brownie takes unlock and stock only; see docs/brownie.md",
        ),
        (
            ["short", "--device", "brownie"],
            "is not shorted: its unlock starts in its bootloader's USB loader",
        ),
        (
            ["unlock", "--device", "brownie", "--overlay", "nowhere.zip"],
            "the layer cannot be read",
        ),
        (
            ["unlock", "--overlay", "anywhere.zip"],
            (
                "--overlay goes with --device brownie or cannoli or cheesecake"
                " or laser, and unlock"
            ),
        ),
    ],
)
def test_the_options_are_checked(
    *,
    arguments: list[str],
    capsys: pytest.CaptureFixture[str],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(name="argv", target=sys, value=["firebreak", *arguments])
    with pytest.raises(SystemExit):
        main.parsed()
    assert message in capsys.readouterr().err


def test_the_ota_is_amazon_s_own_and_pinned() -> None:
    ota = BUILDS[declaration.BROWNIE][declaration.BUILD]
    assert ota.name == (
        "update-kindle-brownie_mt8512_nand-NS6575_user_8349_0013323246980.bin"
    )
    assert ota.url == (
        "https://d1s31zyz7dcc2d.cloudfront.net/2026/10/27/"
        "2df0b264-e5a3-4a0a-a7ef-1da810c4d422/" + ota.name
    )
    assert ota.sha256 == (
        "8e928cc7f1897642e2031078fd2ddb02d32b4799f6eb88a58d539360dacd59f5"
    )
    assert ota.verified
    assert main.fireos_version(build="8349", name=ota.name) == "6.5.7.5"
    # Every build starts stock with adb off: `init.fosflags.sh` is one file in all six
    assert declaration.CONFIG.adb_off_builds == frozenset(BUILDS[declaration.BROWNIE])


@NEEDS_SH
def test_the_other_looks_and_a_colour_of_one_s_own(tmp_path: pathlib.Path) -> None:
    where = tmp_path / "breathe"
    where.mkdir()
    ring = ring_of_files(where / "leds")
    plays(
        ring,
        where,
        "breathe",
        "0,200,255",
        until=lambda: (
            shown(ring, "trigger") == ["none"] * 12
            and shown(ring, "blue") == ["255"] * 12
        ),
    )
    assert shown(ring, "trigger") == ["none"] * 12
    assert shown(ring, "red") == ["0"] * 12
    assert shown(ring, "green") == ["200"] * 12
    assert shown(ring, "blue") == ["255"] * 12

    where = tmp_path / "pulse"
    where.mkdir()
    ring = ring_of_files(where / "leds")
    plays(
        ring,
        where,
        "pulse",
        until=lambda: (
            shown(ring, "trigger") == ["none"] * 12
            and set(shown(ring, "brightness")) <= {"0", "255"}
        ),
    )
    assert set(shown(ring, "brightness")) <= {"0", "255"}

    where = tmp_path / "chase"
    where.mkdir()
    ring = ring_of_files(where / "leds")
    chased = ["0"] * 9 + ["170", "255", "85"]
    plays(
        ring,
        where,
        "chase",
        until=lambda: sorted(shown(ring, "brightness")) == chased,
    )
    assert sorted(shown(ring, "brightness")) == chased

    where = tmp_path / "off"
    where.mkdir()
    ring = ring_of_files(where / "leds")
    dark = ["0"] * 12
    assert (
        plays(
            ring,
            where,
            "off",
            until=lambda: (
                shown(ring, "trigger") == ["none"] * 12
                and shown(ring, "brightness") == dark
            ),
        )
        is None
    )
    assert shown(ring, "trigger") == ["none"] * 12
    assert shown(ring, "brightness") == ["0"] * 12


def test_the_plan_has_no_firmware_upgrade_and_no_bootloader_step() -> None:
    plan = declaration.BL2_BROWNIE_V1_0_0.plan
    assert [type(step).__name__ for step in plan] == [
        "LoadRam",
        "LoadRam",
        "FastbootFlash",
        "LoadRam",
        "Reboot",
        "Backup",
        "Repack",
        "Write",
        "Write",
        "Write",
        "LoadRam",
        "Reboot",
    ]
    # TWRP goes to slot B alone: the recovery loader is started in the RAM and asks
    # stock U-Boot for the recovery itself, so no bootloader of this route is written
    # anywhere.
    assert [(s.image, s.product) for s in plan if isinstance(s, LoadRam)] == [
        ("access", "brownie"),
        ("select-a", declaration.BCB),
        ("recovery-b", declaration.REC),
        ("select-a", declaration.BCB),
    ]
    assert [s.target for s in plan if isinstance(s, FastbootFlash)] == ["boot_b"]
    assert not any(
        isinstance(step, FastbootFlash) and "uboot" in step.image for step in plan
    )
    assert [s.target for s in plan if isinstance(s, Write)] == [
        "system_a",
        "boot_a",
        "uboot_a",
    ]
    assert declaration.BL2_BROWNIE_V1_0_0.name == "bl2-brownie-v1.0.0"
    assert declaration.BL2_BROWNIE_V1_0_0.source is declaration.RECOVERY
    files = declaration.BL2_BROWNIE_V1_0_0.files
    assert set(files) == {"adbd", "tools", "ubivol"}
    assert files["adbd"] is declaration.ADBD
    assert files["tools"] is declaration.TOOLS
    assert files["ubivol"] is declaration.UBIVOL
    for each in (declaration.RECOVERY, *files.values()):
        assert each.url.startswith(declaration.TREE + declaration.RELEASE)
        assert "cannoli" not in each.url
    for each in (declaration.RECOVERY, *files.values()):
        assert len(each.sha256) == 64
        assert each.size


def test_the_recovery_loader_is_the_slot_hook_with_stock_s_own_recovery_trigger() -> (
    None
):
    # The Echo started stock from slot B with the first recovery loader in its uboot_b:
    # the bootloader does not run what this route writes there. So `recovery-b` is
    # started in the RAM, as the slot loaders are, and asks stock U-Boot for the
    # recovery itself. Stock's `check_recovery_mode`, read at 0x41ff8 in the 8349
    # U-Boot, boots the active slot's `-recovery` configuration when the IDME variable
    # `bootmode` is 3, and at 0x4205c stock resets it to 1 at that boot: the trigger is
    # good for one boot. Its `idme` command, at 0x24e0, sets a variable and writes IDME,
    # and returns 0 only when both took. The Echo started this loader, answered
    # `brownie-rec-11`, and came up in TWRP.
    recovery = json.loads((declaration.NAND.assets / "recovery-b.json").read_text())
    select = json.loads((declaration.NAND.assets / "select-a.json").read_text())
    changes = recovery["changes"]
    assert [change["offset"] for change in changes] == [
        change["offset"] for change in select["changes"]
    ]
    # The access loader's two patches, the command dispatcher's check turned off and the
    # call at boot that is pointed at the hook are the slot loader's own bytes.
    same = [0, 1, 2, 4]
    assert [changes[at]["new"] for at in same] == [
        select["changes"][at]["new"] for at in same
    ]
    assert reached(words(changes[4]), 0, 0x185D8) == HOOK
    hook, slot = words(changes[3]), words(select["changes"][3])
    assert len(hook) == 27
    assert len(slot) == 17
    assert hook[0] == slot[0]
    assert hook[-2:] == slot[-2:]
    strings = SLOT + TRIGGER + b"fastboot usb 0\0" + MARKER
    assert bytes.fromhex(changes[-1]["new"]) == strings
    marker = STRINGS + len(strings) - len(MARKER)
    for at, command, character in ((1, SLOT, 12), (11, TRIGGER, 13)):
        # adrp and add name the command, run_command runs it, and whether it returned 0
        # becomes a character of the marker: this is the slot loader's hook, twice over.
        assert named(hook, at, HOOK) == STRINGS + strings.index(command)
        assert [word & 0xFC000000 for word in hook[at + 2 : at + 7]] == [
            word & 0xFC000000 for word in slot[3:8]
        ]
        assert reached(hook, at + 3, HOOK) == 0x308E8  # run_command
        assert named(hook, at + 7, HOOK) == marker
        assert (
            hook[at + 9] == 0x39000000 | character << 10 | 1 << 5
        )  # strb w0, [x1, #n]
    assert named(hook, 21, HOOK) == STRINGS + len(SLOT + TRIGGER)
    assert reached(hook, 24, HOOK) == 0x308E8
    product = words(changes[5])
    assert named(product, 0, 0x3E5E4) == marker  # getvar product answers the marker
    assert reached(product, 2, 0x3E5E4) == 0x3E3E8  # fastboot_okay
    assert recovery["patched_payload_sha256"] == RAN["recovery-b"]
    # The recovery image is packed to boot that configuration, and the loader is started
    # in the RAM: it embeds no boot command for a size to be written into.
    assert declaration.NAND.recovery_config == b"brownie-mt8512-nand-pvt-recovery\0"
    assert declaration.NAND.load == b""
    assert MARKER[:-3].decode() + "11" == declaration.REC  # both commands returned 0


def test_the_repack_edits_brownie_s_fstab_and_names_it(
    tmp_path: pathlib.Path, stock: pathlib.Path
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "magiskpolicy").write_bytes(b"the policy tool")
    daemon = tmp_path / "adbd"
    daemon.write_bytes(b"our adbd")
    image, checks = repack.repack(
        daemon=daemon,
        nand=declaration.NAND,
        recovery=Policy(),
        stock=stock,
        tools=tools,
    )
    assert len(image) <= declaration.NAND.system_limit
    assert checks["fstab.mt8512"] == FSTAB.replace(b"wait,verify,", b"wait,")
    assert "fstab.mt8519" not in checks
    assert set(repack.EDITED) - {"fstab.mt8519"} < set(checks)
    assert (
        repack.edited("fstab.mt8512", FSTAB, declaration.NAND.fstab)
        == checks["fstab.mt8512"]
    )


def test_the_repack_image_may_not_exceed_brownie_s_stock_system(
    tmp_path: pathlib.Path, stock: pathlib.Path
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "magiskpolicy").write_bytes(b"the policy tool")
    daemon = tmp_path / "adbd"
    daemon.write_bytes(b"our adbd")
    small = dataclasses.replace(declaration.NAND, system_limit=1024)
    with pytest.raises(FatalError, match="exceeds its partition"):
        repack.repack(
            daemon=daemon, nand=small, recovery=Policy(), stock=stock, tools=tools
        )


def test_the_restore_puts_the_otas_stock_images_back_on_both_slots_and_no_bootloader(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    aimed(cannoli, monkeypatch, "stock")
    echo, loader = rig
    echo.holds.update({"boot_b": b"TWRP", "uboot_b": b"the rooted bootloader"})
    cannoli.stage_restore()
    assert cannoli.asked == [cannoli.stock_write(build=declaration.BUILD)]
    assert echo.named == ["brownie"]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for slot in "ab":
        for kind in ("system", "boot", "uboot"):
            assert (
                echo.holds[f"{kind}_{slot}"]
                == (declaration.NAND.parts / f"{kind}.img").read_bytes()
            )
    # No raw partition is read of, and no bootloader image is written
    assert not any(action[:1] == ("dump_image",) for action in echo.actions)
    # The eFuse check reads each U-Boot volume as far as it is used, before anything is
    # written: what both slots hold declares no more than the build's U-Boot does
    volumes = echo.volumes()
    reads = [action for action in echo.actions if action[:1] == ("head",)]
    assert reads == [
        ("head", "uboot_a", volumes["uboot_a"].used),
        ("head", "uboot_b", volumes["uboot_b"].used),
    ]
    first = next(
        index for index, action in enumerate(echo.actions) if action[:1] == ("write",)
    )
    assert all(echo.actions.index(read) < first for read in reads)
    assert ("helper", "ubivol.img") in echo.actions
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


def test_the_ring_fills_in_twrp_s_orange_once_adbd_is_ready() -> None:
    # Read in TWRP: the ring is twelve RGB LEDs behind an LP5036 at 0x31 on the first
    # I2C bus. The kernel gives each a directory under /sys/class/leds, lp5036:ledmod_0
    # to lp5036:ledmod_11, with red, green, blue, brightness over all three, and a
    # trigger; the device tree names boot-anim as each one's trigger. Nothing in
    # recovery took the ring over, so it cycled through the kernel's boot animation for
    # as long as recovery ran. The USB init file, which the packer puts in, starts the
    # script with the bind: adbd is ready, and the ring says so. The image with the
    # script in was written to the Echo's `boot_b`, and the Echo, started with volume up
    # held, lit the ring by it.
    usb = (declaration.NAND.assets / "usb.rc").read_text()
    assert (
        "on property:sys.usb.ffs.ready=1\n"
        "    start brownie-usb-bind\n"
        "    start brownie-leds\n"
    ) in usb
    assert (
        "service brownie-leds /sbin/sh /sbin/brownie-leds.sh\n"
        "    disabled\n"
        "    seclabel u:r:recovery:s0\n"
    ) in usb


@NEEDS_SH
def test_the_ring_fills_one_led_at_a_time(tmp_path: pathlib.Path) -> None:
    ring = ring_of_files(tmp_path / "leds")

    def partway() -> bool:
        lit = shown(ring, "brightness")
        return (
            "255" in lit
            and "0" in lit
            and lit == ["255"] * lit.count("255") + ["0"] * lit.count("0")
        )

    plays(ring, tmp_path, until=partway)  # partway in
    lit = shown(ring, "brightness")
    assert "255" in lit
    assert "0" in lit
    assert lit == ["255"] * lit.count("255") + ["0"] * lit.count("0")


def test_the_root_stage_backs_up_repacks_writes_slot_a_and_selects_it(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    echo, loader = rig
    echo.holds["boot_b"] = b"twrp"
    cannoli.stage_root()
    # nothing is one-way on Brownie, and there is no bootloader to write
    assert cannoli.asked == []
    assert echo.named == ["brownie"]
    assert repacked == [
        {
            "daemon": tmp_path / "adbd" / "adbd",
            "key": fireos.adb_key(),
            "nand": declaration.NAND,
            "overlays": (),
            "recovery": echo,
            "stock": declaration.NAND.parts / "system.img",
            "tools": tmp_path / "tools",
        }
    ]
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["system_a"] == BUILT
    assert ("write", "system_a", "system_a.img", CHECKS) in echo.actions
    assert ("write", "boot_a", "boot.img", None) in echo.actions
    assert ("write", "uboot_a", "uboot_a.img", None) in echo.actions
    assert ("helper", "ubivol.img") in echo.actions
    assert not any(action[:1] == ("dump_image",) for action in echo.actions)
    label = "bl2-brownie-v1.0.0 " + declaration.RECOVERY.sha256[:12]
    assert ("backup", f"brownie-{SERIAL}", label) in echo.actions
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


def test_the_rooted_bootloader_answers_boot_mode_8_on_held_volume_up() -> None:  # ruff: ignore[too-many-statements]
    # Volume up is SoC pin 40, KPROW0, and reads 0 while it is held: the stock kernel's
    # device tree gives gpio-keys' volumeup that pin, a GPIO input with its pull up.
    # Stock asks get_bootmode five times in a boot, three of them in board_late_init,
    # once where loadcfg is chosen and once in check_recovery_mode. On 8 stock boots
    # slot B's recovery by itself: boot_partition is set to boot_b, loadcfg takes the
    # configuration with -recovery, and bootargs gets root=/dev/ram0 rw. So the hook
    # answers 8, and writes nothing. A probe read the first stage leaving the key pins
    # two ways in two boots: once as that tree has them, and once with the pull off, the
    # input disabled and pins 40 and 42 outputs; in another boot pin 40 was on another
    # function. So the hook sets pin 40 itself before it reads it, in five registers of
    # the GPIO block, and waits for the pull to bring the pin up. What each register
    # means was read from stock U-Boot's own pinctrl, which sets them for inputs and
    # outputs: data in lies 0x10 past the block's address, 16 bytes a bank of 32 pins,
    # and pin 40 is bit 8 of bank 1.
    root = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    changes = root["changes"]
    # The verity decision and the kernel command line's format, as they ran on the Echo;
    # then get_bootmode's first instruction, and the hook in the padding before the
    # vectors.
    assert [change["offset"] for change in changes] == [
        0x41D54,
        0xB82F6,
        GET_BOOTMODE,
        CAVE,
    ]
    entry, hook = changes[2], changes[3]
    displaced = bytes.fromhex(entry["old"])
    assert displaced == bytes.fromhex("fd7bbda9")  # stp x29, x30, [sp, #-0x30]!
    assert reached(words(entry), 0, GET_BOOTMODE) == CAVE
    planted = bytes.fromhex(hook["new"])
    # The code, then the state, a byte, then the table of settings, short of its last
    # word, which is zero as the padding is.
    assert len(planted) == 192
    assert bytes.fromhex(hook["old"]) == bytes(192)
    code = words({**hook, "new": planted[:132].hex()})

    def named(word: int, at: int) -> int:
        # The payload offset that an adr at `code[at]` names.
        immediate = ((word >> 5 & 0x7FFFF) << 2) | word >> 29 & 3
        return CAVE + 4 * at + signed(immediate, 21)

    def branch(word: int, bits: int, at: int) -> int:
        # The payload offset that a conditional branch at `code[at]` reaches.
        return CAVE + 4 * at + 4 * signed(word >> 5 & ((1 << bits) - 1), bits)

    # Not read yet, or the answer is the one kept: otherwise five settings are written.
    assert code[0] & 0x9F00001F == 0x10000001
    assert named(code[0], 0) == CAVE + 132
    assert code[1] == 0x39400022  # ldrb w2, [x1]
    assert code[2] & 0xFF00001F == 0x35000002  # cbnz w2
    assert branch(code[2], 19, 2) == CAVE + 108  # decided
    assert code[3] & 0x9F00001F == 0x10000003  # adr x3
    assert named(code[3], 3) == CAVE + 136  # the table of settings
    assert code[4] == 0x528000A4  # mov w4, #5: a turn for each setting
    # Each setting: the register's offset is read from the table, the GPIO block's
    # address is added to it, the register is read, bits are cleared and set, only pin
    # 40's, and it is written.
    assert code[5] == 0xB8404465  # ldr w5, [x3], #4
    assert [word & 0xFFE0001F for word in code[6:8]] == [
        0xD2800006,
        0xF2A00006,
    ]  # movz x6, then movk x6, lsl #16
    assert code[6] >> 5 & 0xFFFF | (code[7] >> 5 & 0xFFFF) << 16 == GPIO
    assert code[8:15] == [
        0x8B0600A5,  # add x5, x5, x6
        0xB94000A7,  # ldr w7, [x5]
        0xB8404468,  # ldr w8, [x3], #4: the bits to clear
        0x0A2800E7,  # bic w7, w7, w8
        0xB8404468,  # ldr w8, [x3], #4: the bits to set
        0x2A0800E7,  # orr w7, w7, w8
        0xB90000A7,  # str w7, [x5]
    ]
    assert code[15] == 0x71000484
    assert code[16] & 0xFF00001F == 0x54000001
    assert branch(code[16], 19, 16) == CAVE + 20  # the next setting
    # Eight million turns of a loop that writes nowhere: time for the pull to bring the
    # pin up.
    assert code[17] == 0x52A01004
    assert code[18:20] == [
        0x71000484,
        0x54FFFFE1,
    ]
    assert branch(code[19], 19, 19) == CAVE + 72
    # x0 is built from two halves, and is the data-in register of pins 32 to 63; w0 is
    # what it holds
    assert [word & 0xFFE0001F for word in code[20:22]] == [
        0xD2800000,
        0xF2A00000,
    ]  # movz x0, then movk x0, lsl #16
    assert code[20] >> 5 & 0xFFFF | (code[21] >> 5 & 0xFFFF) << 16 == PIN
    assert code[22] == 0xB9400000  # ldr w0, [x0]
    assert code[23] == 0x52800000 | 8 << 5 | 2  # mov w2, #8
    assert code[24] & 0xFF00001F == 0x36000000
    assert code[24] >> 19 & 31 == 8
    assert branch(code[24], 14, 24) == CAVE + 104  # latch: held
    assert code[25] == 0x52800000 | 1 << 5 | 2  # mov w2, #1: up
    assert code[26] == 0x39000022  # strb w2, [x1]
    assert code[27] == 0x7100001F | 8 << 10 | 2 << 5  # cmp w2, #8
    assert code[28] & 0xFF00001F == 0x54000000  # b.eq
    assert branch(code[28], 19, 28) == CAVE + 124  # held
    assert code[29] == int.from_bytes(displaced, "little")  # what the entry held
    assert reached(code, 30, CAVE) == GET_BOOTMODE + 4  # stock's second instruction
    assert code[31] == 0x52800000 | 8 << 5  # mov w0, #8
    assert code[32] == 0xD65F03C0  # ret
    assert planted[132] == 0  # the state: not read yet
    # Fourteen words of the fifteen: the last, the final setting's bits to set, is the
    # padding's zero.
    assert (
        list(struct.unpack("<14I", planted[136:]))
        == [word for setting in SETTINGS for word in setting][:-1]
    )
    assert root["patched_payload_sha256"] == HOOKED
    assert root["image_size"] == 0xF8000  # uboot_a's size


def test_the_route_tables_brownie_with_no_stale_state_to_upgrade_from() -> None:
    unlock = declaration.BL2_BROWNIE_V1_0_0
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(route, monkeypatch, "fireos6")
        assert cannoli.nand() is declaration.NAND
        table = route.stages()
        assert set(table) == {
            State.LOADER,
            State.NONE,
            State.STOCK_BOOTED,
            State.UNLOCKED_BOOTED,
            State.UNLOCKED_TWRP,
        }
        assert table[State.UNLOCKED_BOOTED] is table[State.NONE]
        assert table[State.NONE].passes == route.INTO_TWRP
        assert table[State.NONE].needs == (declaration.RECOVERY, route.ota_build)
        assert table[State.UNLOCKED_TWRP].needs == (
            route.ota_build,
            unlock.files["adbd"],
            unlock.files["tools"],
            unlock.files["ubivol"],
        )
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_root
        assert table[State.UNLOCKED_TWRP].steps == 7
        assert table[State.NONE].steps == 5
        aimed(route, monkeypatch, "stock")
        table = route.stages()
        assert set(table) == {
            State.LOADER,
            State.NONE,
            State.STOCK_BOOTED,
            State.UNLOCKED_BOOTED,
            State.UNLOCKED_TWRP,
        }
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_restore
        assert table[State.UNLOCKED_TWRP].then == State.STOCK_BOOTED
        assert table[State.UNLOCKED_TWRP].steps == 8
        assert table[State.UNLOCKED_BOOTED].run is cannoli.stage_loader


def test_the_shipped_loader_tables_name_the_stock_payload_and_what_ran_on_a_unit() -> (
    None
):
    tables = sorted(path.stem for path in declaration.NAND.assets.glob("*.json"))
    assert tables == ["access", "recovery-b", "root-a", "select-a"]
    assert set(tables) == set(declaration.NAND.recipes.values())
    for name in tables:
        recipe = json.loads((declaration.NAND.assets / f"{name}.json").read_text())
        assert set(recipe) == {
            "changes",
            "image_size",
            "patched_payload_sha256",
            "stock_payload_sha256",
        }
        assert recipe["stock_payload_sha256"] == declaration.PAYLOAD
        for change in recipe["changes"]:
            old, new = bytes.fromhex(change["old"]), bytes.fromhex(change["new"])
            assert len(old) == len(new) > 0
        assert recipe["image_size"] == (0xF8000 if name == "root-a" else 970752)
    for name, payload in RAN.items():
        recipe = json.loads((declaration.NAND.assets / f"{name}.json").read_text())
        assert recipe["patched_payload_sha256"] == payload
    rooted = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    assert rooted["patched_payload_sha256"] == HOOKED
    assert declaration.NAND.stock["uboot_a"][0] == 970752


def test_the_slot_loader_is_cannoli_s_hook_at_brownie_s_addresses() -> None:
    select = json.loads((declaration.NAND.assets / "select-a.json").read_text())
    access = json.loads((declaration.NAND.assets / "access.json").read_text())
    changes = select["changes"]
    # The access loader's two patches, the command dispatcher's check turned off, the
    # hook in its body, the call at boot that is pointed at the hook, getvar product,
    # the strings.
    assert [change["offset"] for change in changes] == [
        0x3ED64,
        0x4491C,
        0x4489C,
        0x448A4,
        0x185D8,
        0x3E5E4,
        0xAF3A2,
    ]
    assert changes[:2] == access["changes"]
    command, fastboot, marker, *rest = bytes.fromhex(changes[-1]["new"]).split(b"\0")
    assert command == b"bcb write 15 7 1 14 7 1"  # stock's own values: slot A active
    assert fastboot == b"fastboot usb 0"
    assert not any(rest)
    assert marker == declaration.BCB[:-1].encode() + b"?"
    # The Echo started it and it answered `brownie-bcb-1`.
    assert select["patched_payload_sha256"] == RAN["select-a"]


@pytest.mark.usefixtures("rig")
def test_the_state_names_what_a_brownie_is_doing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cannoli, "adb_state", lambda: "device")
    said = {
        "getprop ro.adb.secure": "0",
        "getprop ro.product.device": "brownie",
        "id -u": "0",
    }
    monkeypatch.setattr(
        cannoli, "adb_shell", lambda *, command, **_: said.get(command, "")
    )
    assert cannoli.state() == State.UNLOCKED_BOOTED
    said["getprop ro.product.device"] = (
        "cannoli"  # another Echo is not a rooted Brownie
    )
    assert cannoli.state() == State.BOOTED
    said["getprop sys.boot_completed"] = "1"
    assert cannoli.state() == State.STOCK_BOOTED


def test_the_stock_pins_are_the_hashes_of_the_otas_partitions() -> None:
    with (ROOT / "firebreak/devices/brownie-partitions.csv").open() as source:
        rows = list(csv.reader(source))
    # Each build's table carries what its OTA holds for the three volumes the route
    # writes
    for build in BUILDS[declaration.BROWNIE]:
        surveyed = {
            row[3]: (int(row[4]), row[5])
            for row in rows[1:]
            if row[2] == f"Fire OS 6 {build}"
        }
        assert len(surveyed) == 12
        stock = declaration.nand(build=build).stock
        for volume, image in declaration.NAND.images.items():
            assert stock[volume] == surveyed[image.removesuffix(".img")], build
    surveyed = {
        row[3]: (int(row[4]), row[5]) for row in rows[1:] if row[2] == "Fire OS 6 8349"
    }
    assert declaration.NAND.system_limit == surveyed["system"][0]
    assert declaration.NAND.limits["boot_b"] == declaration.NAND.boot_limit
    assert declaration.BOOT_VOLUME == 50 * (0x40000 - 2 * 4096)
    assert surveyed["boot"][0] <= declaration.BOOT_VOLUME < 2 * surveyed["boot"][0]
    assert declaration.NAND.limits["uboot_b"] == 4 * (0x40000 - 2 * 4096)
    assert declaration.NAND.stock["uboot_a"][0] <= declaration.NAND.limits["uboot_b"]
    assert declaration.NAND.key[0].bit_length() == 2048
    assert declaration.NAND.key[1] == 65537
    assert declaration.NAND.key != cannoli_build.KEY


def test_the_tables_differ_from_cannoli_s_where_the_echos_do() -> None:
    other = cannoli.nand()
    mine = declaration.NAND
    assert mine.fstab == "fstab.mt8512"
    assert other.fstab == "fstab.mt8519"
    assert mine.ramdisk_rc == "init.recovery.mt8512.rc"
    assert mine.recovery_config == b"brownie-mt8512-nand-pvt-recovery\0"
    assert mine.prerequisites == {}
    assert mine.order == ()
    assert mine.bootloader == ()
    assert mine.bootloader_ask == ""
    assert mine.efuse_ask == ""
    assert mine.images == {
        "boot_a": "boot.img",
        "system_a": "system.img",
        "uboot_a": "uboot.img",
    }
    assert mine.made.name == "brownie-made"
    assert mine.parts.name == "brownie-parts-8349"
    assert mine.assets.name == "brownie"
    assert mine.product == "brownie"
    # Every Brownie build's boot image has been surveyed, so the unlock reads which one
    # the Echo holds, as Cannoli's does
    assert mine.boot is declaration.BOOT
    # Brownie's bootloader was read for what its eFuse checks, its TEE and its U-Boot.
    # The route writes no TEE and no bootloader, so the U-Boot alone is compared, and
    # no raw partition is read for it
    assert mine.rollback == {"U-Boot": ("uboot_a", "uboot_b")}


def test_the_udev_rules_reach_the_bootloader_the_loader_and_both_adbs() -> None:
    rules = (ROOT / "contrib/73-brownie.rules").read_text().splitlines()
    bootloader = 'ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000"'
    serial = 'ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000"'
    fastboot = 'ATTR{idVendor}=="1949", ATTR{idProduct}=="02b0"'
    rooted = 'ATTR{idVendor}=="1949", ATTR{idProduct}=="02b8"'
    gadget = 'ATTR{idVendor}=="18d1", ATTR{idProduct}=="d001"'
    assert sum(bootloader in line for line in rules) == 1
    assert sum(serial in line for line in rules) == 1
    assert sum(fastboot in line for line in rules) == 1
    assert sum(rooted in line for line in rules) == 1
    assert sum(gadget in line for line in rules) == 1
    assert len(rules) == 5


def test_the_unlock_names_the_build_by_slot_a_s_boot_image_and_keeps_a_listed_one(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    aimed(cannoli, monkeypatch, "fireos6")
    original, reads = echo.remote_digest, []

    def remote_digest(volume: ubi.Volume, size: int | None = None) -> str:
        reads.append(volume.name)
        return original(volume, size)

    monkeypatch.setattr(echo, "remote_digest", remote_digest)
    # The default build, which has run on an Echo: rooted on its own images, and
    # asked nothing
    assert cannoli.installed_build(echo) == declaration.BUILD
    assert reads == ["boot_a"]
    assert cannoli.rooted_build(echo) == declaration.BUILD
    assert cannoli.asked == []


def test_the_usb_init_is_cannoli_s_but_for_the_echo_s_name() -> None:
    # Read in TWRP: the Echo's kernel has no `mt_usb` device, the one stock's own
    # recovery recovery ramdisk writes the mode of, and adb enumerated without it, as
    # `18d1:d001`, with the gadget bound to `11211000.usb`. The image that ran carried a
    # line that wrote that node: it named nothing, and is gone. What else is Brownie's
    # is the light ring's script, started with the bind and named as a service after it.
    usb = (declaration.NAND.assets / "usb.rc").read_text()
    cannolis = (cannoli_build.ASSETS / "usb.rc").read_text()
    ring = (
        "service brownie-leds /sbin/sh /sbin/brownie-leds.sh\n"
        "    disabled\n"
        "    seclabel u:r:recovery:s0\n"
    )
    assert usb == cannolis.replace("Cannoli-TWRP", "Brownie-TWRP").replace(
        "cannoli-usb-bind", "brownie-usb-bind"
    ).replace(
        "    start brownie-usb-bind\n",
        "    start brownie-usb-bind\n    start brownie-leds\n",
    ) + ("\n" + ring)
    assert "mt_usb" not in usb
    assert not (
        cannoli_build.ASSETS / "leds.sh"
    ).exists()  # Cannoli's Dot has no ring to light


def test_waiting_for_twrp_adopts_the_recovery_that_answers_by_another_serial(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    real_check = echo.check
    checks = 0

    def check() -> None:
        nonlocal checks
        checks += 1
        if checks == 1:
            raise FatalError(message=f"Brownie {ubi.FAILED}")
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


def test_waiting_for_twrp_gives_up_rather_than_take_cannoli_s_adb_failure(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig

    def never() -> None:
        raise FatalError(message=cannoli.ADB_FAILED)

    monkeypatch.setattr(echo, "check", never)
    monkeypatch.setattr(cannoli, "devices", lambda **_: pytest.fail("adopted"))
    ticks = iter(range(0, 10**6, 100))
    monkeypatch.setattr(cannoli.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(cannoli.time, "sleep", lambda _seconds: None)
    with pytest.raises(FatalError, match="Keep slot B selected"):
        REAL_WAIT(echo)


@pytest.mark.usefixtures("rig")
def test_waiting_for_twrp_says_brownie_s_ring_fills_in_orange(
    *, capsys: pytest.CaptureFixture[str]
) -> None:
    REAL_WAIT(cannoli.Recovery())
    said = " ".join(capsys.readouterr().out.split())
    assert (
        "TWRP has no screen, and fills its ring in orange once its adb is ready" in said
    )
    assert (
        "TWRP is on USB as 18d1:d001, Brownie-TWRP, which is not an Amazon device"
        in said
    )
    assert "keeps turning" not in said


def words(change: dict) -> list[int]:
    # A change's replacement bytes, as the instructions they are.
    data = bytes.fromhex(change["new"])
    return [
        int.from_bytes(data[at : at + 4], "little") for at in range(0, len(data), 4)
    ]
