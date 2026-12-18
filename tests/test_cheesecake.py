from __future__ import annotations

import argparse
import csv
import dataclasses
import gzip
import hashlib
import json
import lzma
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import zipfile

import pytest
from conftest import FIT_KEY, FitTree, fit_image, pss_sign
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
from firebreak.devices import BUILDS, DEFAULT_BUILDS, LOADER_UNLOCKS, TARGETS, brownie
from firebreak.devices import cheesecake as declaration
from firebreak.devices.cannoli import CANNOLI, LoadRam
from firebreak.mediatek import fit
from firebreak.plugin import FastbootFlash, Nand, Write
from firebreak.states import State
from firebreak.ui import FatalError

BROWNIE = brownie.BROWNIE
BUILT = b"the system image, built on the computer"
# Stock U-Boot's long help for `fdt`, which gives its place to the button hook
BUTTONS = 0xD5840
CHECKS = {"init.rc": b"on early-init\n\nimport /init.firebreak.rc\n"}
# The control device tree at the end of the payload, where the hook's bus is pinned
DTB = 0xEE4B8
FASTBOOT_OKAY = 0x3F0E8
# What a run asks before it roots a build not marked verified, which waits until a
# Cheesecake has been restored to stock and unlocked from.
FIRST = (
    "rooted Fire OS 6 {} is not yet verified on hardware for the Echo Dot with"
    " Clock (5th Generation), so firebreak asks before it writes one"
)
FIT = b"\xd0\x0d\xfe\xed"
GET_BOOTMODE = 0x1BDC  # stock's own, which the recovery loader answers 8
GRAPHICS = b"ELF" + b"headless memory graphics" + b" backend"
HOOK = 0x45584  # where the slot loaders' hook and the recovery loader's live
LOAD = b"ubi read 41000000 boot_b cb6000;"
LOADED = 0x44E00000  # where the bootloader loads the U-Boot payload
MADE = ("access", "boot_b", "select-a", "select-b", "uboot_a", "uboot_b")
NOTICE = b"fdt: help omitted in Cheesecake button-test build\0"
OTHER = "BUILT-FOR-ANOTHER-DOT"
PAYLOAD = bytes(range(256)) * 8 + LOAD + bytes(range(256)) * 8
PATCHED = b"\x00\x00\x80\x52" + PAYLOAD[4:-2] + b"\x5f\xd6"
# Taken before any fixture replaces them: the real things, for their own tests.
REAL_WAIT = cannoli.wait_recovery
ROOT = pathlib.Path(__file__).resolve().parent.parent
RUN_COMMAND = 0x30560  # stock's own: runs a command line, and returns what it did
SERIAL = "TEST1234"
# The stock functions the button hook calls, where Cheesecake's U-Boot has them
STOCK = {
    "stock_dm_i2c_read": 0x44E4652C,
    "stock_env_set": 0x44E247FC,
    "stock_fastboot_okay": 0x44E3F0E8,
    "stock_get_active": 0x44E01558,
    "stock_i2c_get_chip_for_bus": 0x44E469B4,
    "stock_recovery_cache": 0x44F115B0,
    "stock_udelay": 0x44E932C8,
}
STRINGS = 0xB1F1D  # the bcb long help, which the command table does not point to


class Echo:
    # The Echo as recovery sees it: what it holds, and what firebreak did to it.

    # Cheesecake's volumes, in the order its own init.nand.ubi.rc and
    # init.mt851x.nand.ubi.rc symlink them: Brownie's thirteen, then the
    # co-processors'.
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
            "mcupm_a",
            "mcupm_b",
            "scp_a",
            "scp_b",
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

    def raw_head(self, partition: str, size: int) -> bytes:
        self.actions.append(("raw_head", partition, size))
        return self.holds.get(partition, b"")[:size]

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


# 8349's images beside the default build's: its boot image and its system are its own.
# It is surveyed, so the unlock can tell which build an Echo holds.
@pytest.fixture
def other(monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader]) -> pathlib.Path:
    echo, _ = rig
    directory = beside("8349", declaration.NAND.parts, monkeypatch)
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
    # The OTA's images, and the one bootloader image its four raw partitions take
    for image in (
        *dict.fromkeys(declaration.NAND.images.values()),
        *(f"{name}.img" for name in declaration.BRHGPTLK),
    ):
        one = "brhgptlk.img" if image.startswith("brhgptlk") else image
        (parts / image).write_bytes(
            (b"hsqs" if one == "system.img" else FIT) + one.encode()
        )
    # The Echo holds the default build in slot A, which the survey names by its boot
    # image, the firmware every build ships in each protected volume, and 8888's
    # bootloader in each of its partitions
    echo.holds["boot_a"] = (parts / "boot.img").read_bytes()
    boot = {declaration.BUILD: pinned(parts, "boot.img")}
    monkeypatch.setattr(declaration, "BOOT", boot)
    pins = {
        name: pinned(parts, image) for name, image in declaration.NAND.images.items()
    }
    pins["brhgptlk"] = pinned(parts, "brhgptlk_0.img")
    for name in declaration.BRHGPTLK:
        echo.holds[name] = (parts / f"{name}.img").read_bytes()
    for volume in declaration.ORDER[3:]:
        echo.holds[volume] = (parts / declaration.NAND.images[volume]).read_bytes()
    monkeypatch.setattr(
        declaration,
        "NAND",
        dataclasses.replace(
            declaration.NAND,
            boot=boot,
            made=made,
            parts=parts,
            prerequisites={name: pins[name] for name in declaration.FIRMWARE},
            stock=pins,
        ),
    )
    # What an image of this world declares to the anti-rollback check; the real readers
    # have their own tests
    monkeypatch.setattr(cannoli, "fit_version", declares)
    monkeypatch.setattr(cannoli, "loader_version", declares)
    monkeypatch.setattr(cannoli, "made", lambda **_: cannoli.Made(made))
    monkeypatch.setattr(
        cannoli,
        "loaders_of",
        lambda _parts, _size: {"select-a": b""},
    )
    helper = tmp_path / "ubivol.img"
    helper.write_bytes(b"helper")
    monkeypatch.setattr(cannoli, "fetch", lambda **_: helper)
    files = declaration.BL2_CHEESECAKE_V1_0_0.files
    unpacked = {files["adbd"]: tmp_path / "adbd", files["tools"]: tmp_path / "tools"}
    monkeypatch.setattr(cannoli, "unpack", lambda *, download: unpacked[download])
    aimed(cannoli, monkeypatch, "fireos6")
    return echo, loader


@pytest.fixture
def stock(tmp_path: pathlib.Path) -> pathlib.Path:
    # Cheesecake's stock system image: the files firebreak edits, as stock has them.
    root = directory(
        ("default.prop", file(PROPS)),
        ("fstab.mt8519", file(FSTAB)),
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
    path = tmp_path / "cheesecake-system.img"
    path.write_bytes(squashfs.write(root))
    return path


def adr(word: int, at: int, start: int) -> int:
    # The payload offset that an adr at `code[at]` names.
    assert word & 0x9F000000 == 0x10000000, hex(word)
    immediate = ((word >> 5 & 0x7FFFF) << 2) | (word >> 29 & 3)
    return start + 4 * at + signed(immediate, 21)


def aimed(module: object, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    # Point a module's ARGUMENTS at one of Cheesecake's targets, as its command does.
    assert isinstance(module.ARGUMENTS, argparse.Namespace)
    arguments = module.ARGUMENTS
    target = TARGETS[declaration.CHEESECAKE][name]
    monkeypatch.setattr(name="target", target=arguments, value=target)
    # `stock` gets the device's default build where none is named, as `unlock` gets none
    given = DEFAULT_BUILDS[declaration.CHEESECAKE] if target.unlock is None else ""
    monkeypatch.setattr(name="build", target=arguments, value=given)


# Another build's images beside the default build's, in a directory of their own: its
# boot image and its system are its own, and its firmware is every build's.
def beside(
    build: str, parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    directory = declaration.NAND.parts.with_name(f"cheesecake-parts-{build}")
    directory.mkdir()
    for image, table in (
        ("boot.img", "BOOT"),
        ("mcupm.img", ""),
        ("scp.img", ""),
        ("system.img", "ROOTFS"),
        ("tee1.img", ""),
        ("tee2.img", ""),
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
    # The bootloader is every build's, as the firmware is
    for name in declaration.BRHGPTLK:
        (directory / f"{name}.img").write_bytes((parts / f"{name}.img").read_bytes())
    # The table the route reads carries the survey, which has grown by a build
    monkeypatch.setattr(
        declaration,
        "NAND",
        dataclasses.replace(declaration.NAND, boot=declaration.BOOT),
    )
    return directory


def boot_image(compression: bytes = b"gzip") -> bytes:
    # A stock boot FIT signed as Cheesecake's is: no signed node covers the ramdisk.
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
    tree.prop("default", b"cheesecake-pvt\0")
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
    for magic, surveyed in ((FIT, 1), (b"NANDCFG!", 1)):
        if data.startswith(magic):
            first = data[len(magic) : len(magic) + 1]
            return int(first) if first.isdigit() else surveyed
    return None


def digest(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def flattened(blob: bytes) -> dict[str, dict[str, bytes]]:
    # A flattened device tree's properties, by the path of their node. `blob` is the
    # tree from its fourteenth byte on, as its table carries it: the low half of the
    # strings block's offset, then the header's other fields, then the tree.
    strings = int.from_bytes(blob[14:16], "big")  # its high half is stock's zero
    reserved = struct.unpack_from(">I", blob, 16)[0]
    at, path, tree = reserved, [], {"/": {}}
    while any(blob[at : at + 16]):  # the reservations, each sixteen bytes
        at += 16
    at += 16
    while True:
        token = struct.unpack_from(">I", blob, at)[0]
        at += 4
        if token == 1:  # a node begins
            close = blob.index(b"\0", at)
            path.append(blob[at:close].decode())
            at = -(-(close + 1) // 4) * 4
            tree["/".join(path) or "/"] = {}
        elif token == 2:  # it ends
            path.pop()
        elif token == 3:  # a property
            length, name = struct.unpack_from(">2I", blob, at)
            at += 8
            named = blob.index(b"\0", strings + name)
            key = blob[strings + name : named].decode()
            tree["/".join(path) or "/"][key] = blob[at : at + length]
            at += -(-length // 4) * 4
        elif token == 9:
            return tree
        else:
            assert token == 4, token  # nothing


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
    # Cheesecake's tables with its five checked patch tables under `directory`.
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


def ramdisk(init: str = "init.recovery.mt8519.rc") -> bytes:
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


def signed(value: int, bits: int) -> int:
    # A branch's immediate of `bits` bits, as the signed count of instructions it is.
    return value - (1 << bits) if value & 1 << bits - 1 else value


def test_8349_is_asked_about_until_an_echo_has_run_it(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # 8349 stays unverified until `stock` has put a build back on a Cheesecake, though
    # rooted 8349 ran on one on 2026-12-16, so the unlock asks before it writes it
    repacking(monkeypatch, tmp_path)
    other = beside("8349", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (other / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [FIRST.format("8349")]
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["boot_a"] == (other / "boot.img").read_bytes()


def test_8349_is_not_asked_about_once_an_echo_has_run_it(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    repacking(monkeypatch, tmp_path)
    builds = BUILDS[declaration.CHEESECAKE]
    monkeypatch.setitem(
        builds, "8349", dataclasses.replace(builds["8349"], verified=True)
    )
    other = beside("8349", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (other / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == []
    assert echo.holds["boot_a"] == (other / "boot.img").read_bytes()


def test_a_backup_names_cheesecake_and_suits_no_other_echo(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read(*_args: object, **kwargs: object) -> types.SimpleNamespace:
        kwargs["stdout"].write(b"data")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", read)
    recovery = ubi.Recovery(SERIAL, product="cheesecake")
    monkeypatch.setattr(
        recovery, "remote_digest", lambda _: hashlib.sha256(b"data").hexdigest()
    )
    saved = tmp_path / "backup"
    assert recovery.backup(saved, inventory(), "label")["product"] == "cheesecake"
    with pytest.raises(FatalError, match="Backup belongs to a different device"):
        ubi.load_backup(saved, SERIAL, "label")
    assert ubi.load_backup(saved, SERIAL, "label", product="cheesecake") == {
        "bundle": "label",
        "format": 1,
        "product": "cheesecake",
        "serial": SERIAL,
        "volumes": {
            name: {"sha256": hashlib.sha256(b"data").hexdigest(), "size": 4}
            for name in ubi.BACKUP_VOLUMES
        },
    }


@pytest.mark.usefixtures("rig")
def test_a_bootloader_declaring_more_than_the_build_s_stops_stock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The bootloader burns its own version upward, and whether BL2 refuses a lower one
    # is not read, so the build's is not written over one that declares more
    echo = cannoli.Recovery()
    echo.holds["brhgptlk_2"] = b"NANDCFG!2 a bootloader no survey has read"
    aimed(cannoli, monkeypatch, "stock")
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8888's bootloader declares anti-rollback version 1, below the 2"
            r" this Echo's firmware already runs, so its eFuse would refuse it. Nothing"
            r" was written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_a_bootloader_that_is_8888_s_already_is_neither_asked_about_nor_written(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    cannoli.stage_root()
    assert cannoli.asked == [FIRST.format("8888")]
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize("held", [b"NANDCFG!0 an older bootloader", b"unreadable"])
def test_a_bootloader_write_that_may_raise_the_efuse_says_so(
    held: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    # The bootloader burns its own version upward when it starts, and whether BL2
    # refuses a lower one is not read: over one that declares less, or nothing
    # firebreak can read, the unlock's question says the write may be one-way
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    for name in declaration.BRHGPTLK:
        echo.holds[name] = held
    cannoli.stage_root()
    # The build is asked about first, then the bootloader
    assert cannoli.asked == [
        FIRST.format("8888"),
        (
            "write the 8888 bootloader, four volumes, which may be one-way: this Echo's"
            " bootloader declares a lower anti-rollback version than the build's, or"
            " none firebreak can read, and the build's burns the eFuse up to its own"
            " when it first starts"
        ),
    ]
    assert echo.written()[:4] == list(declaration.BRHGPTLK)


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
    assert "TWRP is in slot B: docs/cheesecake.md says how" in stopped.value.message
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_a_changed_slot_b_is_never_left_for_rooted_fire_os(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As on Cannoli: what recovery came from is kept as it was to the end, or the Echo
    # is left in recovery with slot B still selected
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


def test_a_layer_made_for_another_build_is_put_on_the_echo(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # An Echo on 8888 and a layer made for 8149: it is put on rooted 8149 with the
    # layer in it, and asked first, since no Cheesecake has run rooted 8149
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", declaration.NAND.parts, monkeypatch)
    monkeypatch.setattr(
        cannoli.ARGUMENTS, "overlays", (packed(tmp_path, "8149"),), raising=False
    )
    echo, _ = rig
    cannoli.stage_root()
    assert cannoli.asked == [FIRST.format("8149")]
    assert repacked[0]["overlays"][0].build == "8149"
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()


def test_a_layer_may_be_baked_into_cheesecake(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layer = packed(tmp_path, declaration.BUILD)
    monkeypatch.setattr(
        name="argv",
        target=sys,
        value=[
            "firebreak",
            "unlock",
            "--device",
            "cheesecake",
            "--overlay",
            str(layer),
        ],
    )
    options = main.parsed()
    assert options.device == "cheesecake"
    assert options.target is None


def test_a_loader_signed_under_another_key_than_cheesecake_s_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    tables = patch_tables(tmp_path / "assets")  # the key its BL2 verifies under
    with pytest.raises(FatalError, match="Resealing changed the Cheesecake loader"):
        cannoli_build.loaders(fit_image(PAYLOAD), 0, nand=tables)


def test_a_ramdisk_with_another_echo_s_init_file_is_not_packed() -> None:
    # The route packs one init file, the one of the SoC its own fstab names. Cannoli's
    # is named as Cheesecake's is; Brownie's, and one no Echo here has, are refused.
    for init in ("init.recovery.mt8512.rc", "init.recovery.mt8599.rc"):
        with pytest.raises(FatalError, match="not one this route packs"):
            cannoli_build.recovery(
                boot_image(), ramdisk(init), GRAPHICS, declaration.NAND
            )
    assert "init.recovery.mt8519.rc" in {
        name
        for name, _, _ in cannoli_build.read_cpio(
            lzma.decompress(
                fit.Fit(
                    cannoli_build.recovery(
                        boot_image(), ramdisk(), GRAPHICS, declaration.NAND
                    )
                ).prop(cannoli_build.RAMDISK, "data"),
                format=lzma.FORMAT_ALONE,
            )
        )
    }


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
            r"Fire OS 8888's U-Boot declares anti-rollback version 1, below the 2 this"
            r" Echo's firmware already runs, so its eFuse would refuse it. Nothing was"
            r" written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_a_unit_missing_a_firmware_volume_is_stale_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A volume the route cannot read is not one that carries 8888's image. Such a
    # unit is not rooted where it stands: it is stale, and the upgrade stops on the
    # missing volume before anything is asked
    echo = cannoli.Recovery()
    volumes = Echo.volumes()
    del volumes["tee2"]
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    assert cannoli.stale(echo) is True
    assert cannoli.state() == State.STALE_TWRP


def test_a_unit_on_older_firmware_is_stale_and_the_upgrade_s_its_state(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # One protected volume that is not 8888's makes the unit stale, as a unit on the
    # launch firmware is, and TWRP on it is the state the upgrade runs from
    echo, _ = rig
    echo.holds["scp_a"] = b"the 2022 SCP"
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    assert cannoli.stale(echo) is True
    assert cannoli.state() == State.STALE_TWRP
    # Slot B's own copies are not read for it: a unit is told by mcupm_a, scp_a and
    # the TEE pair
    echo.holds["scp_b"] = b"the 2022 SCP"
    echo.holds["scp_a"] = (declaration.NAND.parts / "scp.img").read_bytes()
    cannoli.STALE.clear()
    assert cannoli.stale(echo) is False


def test_a_unit_on_the_build_s_firmware_is_never_stale_so_nothing_is_upgraded(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    echo, _ = rig
    monkeypatch.setattr(cannoli, "adb_state", lambda: "recovery")
    assert cannoli.state() == State.UNLOCKED_TWRP
    assert cannoli.stale(echo) is False
    cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert echo.written() == []


@pytest.mark.usefixtures("rig")
def test_a_unit_upgraded_by_an_older_tool_gets_its_bootloader_during_the_install(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The firmware is 8888's, as an earlier `stock` left a launch unit, and one of the
    # four partitions holds another bootloader: the unlock writes it, asked on its own
    repacking(monkeypatch, tmp_path)
    echo = cannoli.Recovery()
    del echo.holds["brhgptlk_2"]
    cannoli.stage_root()
    assert cannoli.asked == [FIRST.format("8888"), declaration.BOOTLOADER]
    assert "eFuse" not in cannoli.asked[1]
    assert echo.written() == ["brhgptlk_2", "system_a", "boot_a", "uboot_a"]


@pytest.mark.usefixtures("rig", "other")
def test_an_older_listed_build_is_rooted_in_place_asking_first(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader], tmp_path: pathlib.Path
) -> None:
    # 8149 is listed and ships the U-Boot of every build, so it is rooted where it
    # stands, from its own system and with its own boot image. No Cheesecake has
    # run rooted 8149, so that is asked first
    repacked = repacking(monkeypatch, tmp_path)
    older = beside("8149", declaration.NAND.parts, monkeypatch)
    echo, _ = rig
    echo.holds["boot_a"] = (older / "boot.img").read_bytes()
    cannoli.stage_root()
    assert cannoli.asked == [FIRST.format("8149")]
    assert repacked[0]["stock"] == older / "system.img"
    assert echo.written() == ["system_a", "boot_a", "uboot_a"]
    assert echo.holds["system_a"] == BUILT
    assert echo.holds["boot_a"] == (older / "boot.img").read_bytes()


@pytest.mark.usefixtures("rig", "other")
def test_an_ota_part_of_another_build_is_refused_by_the_build_s_own_pins() -> None:
    # 8349's boot image is not 8888's: a run that asks for 8888 stops on it.
    tables = declaration.nand(build="8349")
    with pytest.raises(FatalError) as stopped:
        cannoli.verify_parts(
            cannoli.Parts(tables.parts, tables.images), declaration.BUILD
        )
    assert stopped.value.message == (
        "OTA part differs from the pinned 8888 image: boot.img"
    )
    cannoli.verify_parts(cannoli.Parts(tables.parts, tables.images), "8349")


@pytest.mark.usefixtures("rig")
@pytest.mark.parametrize(
    "name",
    [
        "boot",
        "mcupm",
        "scp",
        "system",
        "tee1",
        "tee2",
        "uboot",
        "brhgptlk_0",
        "brhgptlk_1",
        "brhgptlk_2",
        "brhgptlk_3",
    ],
)
def test_an_ota_part_that_is_not_the_pinned_8888_one_is_refused(name: str) -> None:
    (declaration.NAND.parts / f"{name}.img").write_bytes(FIT + b"another image")
    parts = cannoli.Parts(declaration.NAND.parts, declaration.NAND.images)
    with pytest.raises(FatalError, match="differs from the pinned 8888 image"):
        cannoli.verify_parts(parts, declaration.BUILD)


def test_cannoli_and_brownie_keep_their_own_tables() -> None:
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        assert cannoli.nand() is declaration.NAND
        monkeypatch.setattr(name="target", target=route.ARGUMENTS, value="")
        assert cannoli.nand().product == "cannoli"
        for device, product in ((CANNOLI, "cannoli"), (BROWNIE, "brownie")):
            monkeypatch.setattr(
                name="target", target=route.ARGUMENTS, value=TARGETS[device]["fireos6"]
            )
            assert cannoli.nand() == cannoli.nand()
            assert cannoli.nand().product == product
            assert cannoli.nand().key != declaration.NAND.key
        monkeypatch.setattr(
            name="target",
            target=route.ARGUMENTS,
            value=TARGETS[CANNOLI]["fireos6"],
        )
        assert State.STALE_TWRP in route.stages()  # Cannoli's upgrade from 6562
        aimed(route, monkeypatch, "fireos6")
        assert (
            State.STALE_TWRP in route.stages()
        )  # Cheesecake's, from its launch firmware


@pytest.mark.usefixtures("rig")
def test_declared_reads_the_highest_version_of_each_kind_off_the_echo() -> None:
    echo = cannoli.Recovery()
    echo.holds |= {
        "tee1": FIT + b"1 the TEE",
        "tee2": FIT + b"3 a TEE no survey has read",
        "uboot_a": FIT + b"the U-Boot",
        "uboot_b": FIT + b"3 a U-Boot no survey has read",
    }
    volumes = echo.volumes()
    # The co-processors hold 8888's images, which declare 1 in this world, and so does
    # the bootloader
    assert cannoli.declared(echo) == {
        "MCUPM": 1,
        "SCP": 1,
        "TEE": 3,
        "U-Boot": 3,
        "bootloader": 1,
    }
    # Each volume as far as it is used, and the first erase block of each raw partition
    assert ("head", "uboot_a", volumes["uboot_a"].used) in echo.actions
    assert ("head", "uboot_b", volumes["uboot_b"].used) in echo.actions
    assert ("head", "tee2", volumes["tee2"].used) in echo.actions
    assert [action for action in echo.actions if action[:1] == ("raw_head",)] == [
        ("raw_head", name, cannoli.BOOTLOADER_BYTES) for name in declaration.BRHGPTLK
    ]
    # A volume being updated, or holding nothing firebreak can read, is not compared
    echo.actions.clear()
    echo.holds["uboot_b"] = b"erased"
    volumes["uboot_a"] = dataclasses.replace(volumes["uboot_a"], updating=1)
    echo.volumes = lambda: volumes
    echo.holds["brhgptlk_2"] = b"NANDCFG!0 an older bootloader"
    echo.holds["brhgptlk_3"] = b"erased"
    assert cannoli.declared(echo) == {
        "MCUPM": 1,
        "SCP": 1,
        "TEE": 3,
        "bootloader": 1,
    }
    assert not any(action[:2] == ("head", "uboot_a") for action in echo.actions)
    # The highest of a kind is taken over the bootloader's partitions too
    assert ("raw_head", "brhgptlk_3", cannoli.BOOTLOADER_BYTES) in echo.actions


def test_every_build_ships_the_firmware_the_route_writes_only_where_it_differs() -> (
    None
):
    # The route writes 8888's firmware over whatever a unit holds only where its
    # volumes differ from the build's, and roots a listed build where it stands, which
    # holds on an Echo of any build only if every build ships the same ones.
    with (ROOT / "firebreak/devices/cheesecake-partitions.csv").open() as source:
        rows = list(csv.reader(source))
    builds: dict[str, dict[str, str]] = {}
    for _device, _model, build, partition, _bytes, checksum in rows[1:]:
        builds.setdefault(build, {})[partition] = checksum
    assert len(builds) == 6
    newest = builds["Fire OS 6 8888"]
    for build, images in builds.items():
        for partition in ("uboot", "tee1", "tee2", "scp", "mcupm"):
            assert images[partition] == newest[partition], (build, partition)
    older = builds["Fire OS 6 8149"]
    assert older["boot"] != newest["boot"]
    assert older["system"] != newest["system"]


def test_every_listed_build_is_one_a_layer_may_be_made_for() -> None:
    # What a layer may name is what `unlock` roots where it stands: all six here, as
    # every build ships one firmware
    port = overlay.Overlay("port", "1", "6562", (), (), (), {})
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        for build in BUILDS[declaration.CHEESECAKE]:
            given = (dataclasses.replace(port, build=build),)
            named = cannoli.layer_build(device=declaration.CHEESECAKE, given=given)
            assert named == build


def test_every_listed_build_is_rooted_where_it_stands() -> None:
    # Each of the six ships the U-Boot of every build, so the loaders fit each
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        builds = BUILDS[declaration.CHEESECAKE]
        assert [build for build in builds if cannoli.same_firmware(build=build)] == [
            "6562",
            "8149",
            "8338",
            "8344",
            "8349",
            "8888",
        ]


def test_every_stock_build_is_pinned_and_its_ota_is_named_for_cheesecake_and_it() -> (
    None
):
    builds = BUILDS[declaration.CHEESECAKE]
    assert set(declaration.BOOT) == set(declaration.ROOTFS) == set(builds)
    # The six OTAs ftvdb lists
    assert set(builds) == {"6562", "8149", "8338", "8344", "8349", "8888"}
    for build, download in builds.items():
        assert download.name.startswith("update-kindle-cheesecake-NS")
        assert f"_user_{build}_" in download.name
    # None of the six is marked verified, as `stock` has put no build back on a
    # Cheesecake, though rooted 8349 has run on one
    assert not [build for build, ota in builds.items() if ota.verified]
    for build in builds:
        table = declaration.nand(build=build)
        # One U-Boot in every build; each its own boot image and system
        assert table.stock["uboot_a"] == declaration.NAND.stock["uboot_a"]
        assert table.stock["boot_a"] == declaration.BOOT[build]
        assert table.stock["system_a"] == declaration.ROOTFS[build]
        assert table.parts.name == f"cheesecake-parts-{build}"
        assert table.made == declaration.NAND.made
    assert declaration.nand() is declaration.NAND
    assert declaration.nand(build="8149").boot is declaration.BOOT


@pytest.mark.usefixtures("rig", "other")
def test_extracted_reads_another_build_s_images_out_of_its_ota(
    other: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {file.name: file.read_bytes() for file in other.iterdir()}
    (other / "system.img").unlink()
    asked: list[str] = []
    filled: list[pathlib.Path] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        filled.append(work)
        for name in wanted:
            if not (work / f"{name}.img").is_file():
                (work / f"{name}.img").write_bytes(held[f"{name}.img"])

    def download(*, build: str, **_: object) -> pathlib.Path:
        asked.append(build)
        return other / "ota.bin"

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(cannoli.updates, "download", download)
    assert (
        cannoli.extracted(build="8349").image("system_a").read_bytes()
        == held["system.img"]
    )
    # The default build's images, kept beside them, are neither read nor written
    assert asked == ["8349"]
    assert filled == [other]


@pytest.mark.usefixtures("rig")
def test_extracted_reads_every_image_out_of_the_ota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (declaration.NAND.parts / "uboot.img").unlink()
    (declaration.NAND.parts / "scp.img").unlink()
    seen: list[tuple[str, ...]] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        seen.append(wanted)
        for name in wanted:
            # The bootloader is one image, under each of its partitions' names
            one = "brhgptlk" if name.startswith("brhgptlk") else name
            (work / f"{name}.img").write_bytes(
                (b"hsqs" if one == "system" else FIT) + one.encode() + b".img"
            )

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(
        cannoli.updates, "download", lambda **_: declaration.NAND.parts / "ota.bin"
    )
    found = cannoli.extracted()
    assert found.image("scp_a") == declaration.NAND.parts / "scp.img"
    assert found.image("scp_b") == declaration.NAND.parts / "scp.img"
    # The bootloader's four partitions take one image, read out under each name
    assert found.image("brhgptlk_3") == declaration.NAND.parts / "brhgptlk_3.img"
    assert seen == [
        (
            "boot",
            "mcupm",
            "scp",
            "system",
            "tee1",
            "tee2",
            "uboot",
            *declaration.BRHGPTLK,
        )
    ]


@pytest.mark.usefixtures("rig")
def test_no_launch_firmware_is_read_for_a_cheesecake_so_none_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The launch firmware of no Cheesecake has been read: nothing is said of it before
    # the eFuse is asked about, whatever a unit holds
    echo = cannoli.Recovery()
    echo.holds["scp_a"] = b"the 2022 SCP"
    said: list[str] = []
    monkeypatch.setattr(cannoli, "say", lambda *, text: said.append(text))
    monkeypatch.setattr(cannoli, "confirm", lambda *, what, **_: said.append(what))
    cannoli.stage_upgrade()
    assert cannoli.LAUNCH_HELD not in said
    assert declaration.EFUSE in said


def test_recovery_answers_for_cheesecake_and_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recovery = ubi.Recovery(SERIAL, product="cheesecake")
    responses = {
        "cat /proc/cmdline": "root=/dev/ram0",
        "getprop ro.product.device": "cheesecake",
        "getprop ro.twrp.version": "3.7.0_9-0",
        "id -u": "0",
    }
    monkeypatch.setattr(recovery, "command", lambda *_a, **_k: b"recovery")
    monkeypatch.setattr(recovery, "shell", lambda command: responses[command])
    recovery.check()
    responses["getprop ro.product.device"] = "cannoli"
    with pytest.raises(FatalError, match="Recovery is not Cheesecake"):
        recovery.check()
    monkeypatch.setattr(recovery, "command", lambda *_a, **_k: b"device")
    with pytest.raises(FatalError, match="Boot Cheesecake slot B TWRP first"):
        recovery.check()

    def fails(*_args: object, **_kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(subprocess, "run", fails)
    real = ubi.Recovery(SERIAL, product="cheesecake")
    with pytest.raises(FatalError) as stopped:
        real.command("get-state")
    assert stopped.value.message == f"Cheesecake {ubi.FAILED}"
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
    assert entries["init.recovery.mt8519.rc"] == b"\n"
    assert entries["init.recovery.usb.rc"] == (assets / "usb.rc").read_bytes()
    assert entries["sbin/cheesecake-usb-bind.sh"] == (assets / "bind.sh").read_bytes()
    # Nothing takes the clock display over, as nothing takes Cannoli's ringless Dot
    assert not (assets / "leds.sh").exists()
    assert entries["sbin/libminuitwrp.so"] == GRAPHICS
    assert entries["prop.default"] == (
        b"ro.adb.secure=1\n\nro.adb.secure=0\nro.twrp.headless=1\n"
    )


@pytest.mark.usefixtures("rig", "other")
def test_stock_puts_another_listed_build_back_from_its_own_images(
    other: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    echo = cannoli.Recovery()
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8349")
    cannoli.stage_restore()
    # Every build ships one firmware, so none of its volumes is written or asked about
    assert cannoli.asked == [cannoli.stock_write(build="8349")]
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
            assert echo.holds[f"{kind}_{slot}"] == (other / f"{kind}.img").read_bytes()


@pytest.mark.usefixtures("rig")
def test_stock_refuses_a_build_whose_firmware_declares_less_than_the_echo_s(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The bootloader refuses a TEE that declares less than the eFuse's version, so
    # 8888's is not written over one that declares more
    echo = cannoli.Recovery()
    aimed(cannoli, monkeypatch, "stock")
    echo.holds["tee1"] = FIT + b"2 a TEE no survey has read"
    with pytest.raises(
        FatalError,
        match=(
            r"Fire OS 8888's TEE declares anti-rollback version 1, below the 2 this"
            r" Echo's firmware already runs, so its eFuse would refuse it. Nothing was"
            r" written"
        ),
    ):
        cannoli.stage_restore()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_stock_s_bootloader_question_says_a_write_may_raise_the_efuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    for name in declaration.BRHGPTLK:
        echo.holds[name] = b"NANDCFG!0 an older bootloader"
    aimed(cannoli, monkeypatch, "stock")
    cannoli.stage_restore()
    # The bootloader is asked about on its own, after the slots' question, and its
    # partitions are written before the slots
    assert cannoli.asked == [
        cannoli.stock_write(build=declaration.BUILD),
        (
            "write the 8888 bootloader, four volumes, which may be one-way: this Echo's"
            " bootloader declares a lower anti-rollback version than the build's, or"
            " none firebreak can read, and the build's burns the eFuse up to its own"
            " when it first starts"
        ),
    ]
    assert echo.written()[:4] == list(declaration.BRHGPTLK)
    for name in declaration.BRHGPTLK:
        assert echo.holds[name] == (declaration.NAND.parts / f"{name}.img").read_bytes()


@pytest.mark.usefixtures("rig")
def test_stock_writes_the_firmware_volumes_where_the_echo_s_differs(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A unit on older firmware: each protected volume gets 8888's image after slot A's
    # own, and the question names them and the kinds whose write may burn the eFuse
    echo, _ = rig
    aimed(cannoli, monkeypatch, "stock")
    firmware = declaration.ORDER[3:]
    echo.holds.update({name: b"the 2022 " + name.encode() for name in firmware})
    cannoli.stage_restore()
    assert cannoli.asked == [
        cannoli.stock_write(
            build=declaration.BUILD, firmware=firmware, raising=("MCUPM", "SCP", "TEE")
        )
    ]
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        *firmware,
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    for name in firmware:
        assert (
            echo.holds[name]
            == (declaration.NAND.parts / declaration.NAND.images[name]).read_bytes()
        )


def test_the_asset_names_are_cheesecake_s() -> None:
    assert sorted(path.name for path in declaration.NAND.assets.iterdir()) == [
        "access.json",
        "bind.sh",
        "recovery-b.json",
        "root-a.json",
        "select-a.json",
        "select-b.json",
        "uboot_buttons.S",
        "usb.rc",
    ]
    usb = (declaration.NAND.assets / "usb.rc").read_bytes()
    assert usb.count(b"${ro.serialno}") == 1
    assert usb.count(b"Cheesecake-TWRP") == 1
    assert usb.count(b"cheesecake-usb-bind") == 3  # started, named as a service, bound
    assert b"cannoli" not in usb.lower()
    assert b"brownie" not in usb.lower()
    bind = declaration.NAND.assets / "bind.sh"
    assert bind.read_bytes().startswith(b"#!/sbin/sh\n")
    text = bind.read_text()
    assert "cheesecake-usb.log" in text
    assert "cannoli" not in text.lower()


def test_the_bootloader_of_another_build_is_asked_for_by_its_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aimed(cannoli, monkeypatch, "stock")
    assert cannoli.bootloader_write(build=declaration.BUILD) == declaration.BOOTLOADER
    assert (
        cannoli.bootloader_write(build="8349")
        == "write the 8349 bootloader, four volumes"
    )


def test_the_button_hook_assembles_from_its_source() -> None:
    # Cannoli's source, with its marker named for Cheesecake: assembled and linked
    # where its table plants it, with stock's functions at Cheesecake's addresses, it is
    # what the table holds, byte for byte.
    source = declaration.NAND.assets / "uboot_buttons.S"
    cannolis = cannoli_build.ASSETS / "uboot_buttons.S"
    assert source.read_bytes() == cannolis.read_bytes().replace(
        b"cannoli", b"cheesecake"
    )
    tools = ("llvm-mc", "ld.lld", "llvm-objcopy")
    if not all(shutil.which(tool) for tool in tools):
        pytest.skip("llvm-mc, ld.lld and llvm-objcopy are not installed")
    hook = BUTTONS + 0x50
    with tempfile.TemporaryDirectory() as directory:
        base = pathlib.Path(directory)
        # The symbols hidden, as ones another object might define: LLVM would otherwise
        # rewrite a pair that names one into a load through a table of globals.
        (base / "hook.s").write_text(
            ".set PROBE, 0\n"
            + "".join(f".hidden {name}\n" for name in STOCK)
            + source.read_text()
        )
        subprocess.run(
            [
                "llvm-mc",
                "-triple=aarch64",
                "-filetype=obj",
                "-o",
                str(base / "hook.o"),
                str(base / "hook.s"),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ld.lld",
                "-o",
                str(base / "hook.elf"),
                f"-Ttext={LOADED + hook:#x}",
                *(f"--defsym={name}={value:#x}" for name, value in STOCK.items()),
                str(base / "hook.o"),
            ],
            check=True,
        )
        subprocess.run(
            [
                "llvm-objcopy",
                "-O",
                "binary",
                "--only-section=.text",
                str(base / "hook.elf"),
                str(base / "hook.bin"),
            ],
            check=True,
        )
        assembled = (base / "hook.bin").read_bytes()
    root = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    change = root["changes"][3]
    planted = bytes.fromhex(change["new"])
    assert change["offset"] == BUTTONS
    assert planted[:0x50] == NOTICE.ljust(0x50, b"\0")
    # Its code, then what it reads and writes, to the last byte of the command it
    # gives stock; the padding's zeros are left as they are.
    # the command's own NUL ends it
    assert len(assembled) == 450
    assert assembled.endswith(b"reset\0")
    assert planted[0x50 : 0x50 + len(assembled)] == assembled
    assert not any(planted[0x50 + len(assembled) :])


def test_the_device_is_the_echo_dot_with_a_clock_of_2022_on_mt8519() -> None:
    assert declaration.CHEESECAKE.models == {"AEOCZ"}
    assert declaration.CHEESECAKE.name == declaration.CHEESECAKE.product == "cheesecake"
    assert declaration.CHEESECAKE.title == "Echo Dot with Clock (5th Generation)"
    assert declaration.CHEESECAKE.twrp_models == {"Cheesecake-TWRP", "omni_cheesecake"}
    assert declaration.BL2_CHEESECAKE_V1_0_0.requires <= declaration.CHEESECAKE.features
    assert declaration.CHEESECAKE in LOADER_UNLOCKS
    assert declaration.CHEESECAKE in main.DEVICES.values()
    # Cannoli's Echo with a clock on it: the same NAND route, reached over the same
    # three test pads under the rubber foot
    assert declaration.CHEESECAKE.features == BROWNIE.features == CANNOLI.features
    assert declaration.CHEESECAKE.short_gesture is CANNOLI.short_gesture
    assert declaration.CHEESECAKE.unlock_keeps_misc is CANNOLI.unlock_keeps_misc
    assert declaration.CONFIG.default_build == declaration.BUILD == "8888"
    assert DEFAULT_BUILDS[declaration.CHEESECAKE] == "8888"


def test_the_help_says_what_of_cheesecake_has_run() -> None:
    guides = main.target_help().split(
        "commands for the Echo Dot with Clock (5th Generation):"
    )
    assert len(guides) == 2
    block = " ".join(guides[1].split("commands for ")[0].split())
    # Rooted 8349 ran on one Cheesecake on 2026-12-16; `stock` and the other builds did
    # not, and the help says no more than the first
    assert "It has run on one Cheesecake, on 8349." in block
    assert "Nothing of it has run" not in block
    assert "soldered USB connection" in block
    assert "docs/cheesecake.md" in block


def test_the_loader_patch_tables_are_cheesecake_s_to_have(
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
            "Firebreak has no Cheesecake patches for the access loader yet; see"
            " docs/cheesecake.md"
        ),
    ):
        cannoli.loaders_of(cannoli.Parts(parts, declaration.NAND.images), 0)


def test_the_loader_stage_stops_before_flashing_where_a_volume_size_differs(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Slot B's sizes are Cannoli's, assumed: a Cheesecake that reports others is left
    # as it is, with nothing flashed
    limits = declaration.NAND.limits
    monkeypatch.setattr(
        Loader,
        "variable",
        staticmethod(lambda name: hex(limits[name.partition(":")[2]] + 0x1000)),
    )
    echo, loader = rig
    with pytest.raises(FatalError, match="Unexpected Cheesecake B partition size"):
        cannoli.stage_loader()
    assert cannoli.asked == [cannoli.FIRST_WRITE]
    assert echo.named == ["cheesecake"]
    assert loader.actions == [("ram", "access", "cheesecake")]


def test_the_loader_stage_writes_slot_b_up_to_its_reboot_and_waits_for_twrp(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    waited: list[str] = []
    monkeypatch.setattr(
        cannoli, "wait_recovery", lambda _recovery: waited.append("yes")
    )
    echo, loader = rig
    cannoli.stage_loader()
    made = declaration.NAND.made
    assert cannoli.asked == [cannoli.FIRST_WRITE]
    assert echo.named == ["cheesecake"]
    # As on Cannoli: TWRP to boot_b, the loader that boots it to uboot_b, slot B
    # selected, and a restart into it
    assert loader.actions == [
        ("ram", "access", "cheesecake"),
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "flash", "boot_b", str(made / "boot_b.img")),
        ("fastboot", "flash", "uboot_b", str(made / "uboot_b.img")),
        ("ram", "select-b", declaration.BCB),
        ("fastboot", "reboot"),
    ]
    assert waited == ["yes"]
    assert echo.actions == []


def test_the_loaders_are_cannoli_s_five_and_the_recovery_one_names_the_image(
    tmp_path: pathlib.Path,
) -> None:
    made = cannoli_build.loaders(
        fit_image(PAYLOAD),
        0xABCDEF,
        nand=patch_tables(tmp_path / "assets", key=FIT_KEY),
    )
    # access and select-a for the RAM, select-b and the rooted bootloader for the
    # route's own second stage to write, and the recovery loader, which goes to
    # uboot_b: the bootloader starts it, and it boots slot B's recovery itself.
    assert sorted(made) == ["access", "select-a", "select-b", "uboot_a", "uboot_b"]
    for image, data in made.items():
        final = fit.Fit(data)
        assert final.prop(fit.IMAGE, "data") == (
            PATCHED.replace(LOAD, b"ubi read 41000000 boot_b abcdef;")
            if image == "uboot_b"
            else PATCHED
        )
        assert fit.verifies(final, FIT_KEY)  # the key the table gives
        assert len(data) == 12288
    # The recovery loader's boot command names the recovery image's size, and no
    # other loader's command is touched
    assert b"ubi read 41000000 boot_b abcdef;" in made["uboot_b"]
    for data in (made["access"], made["select-a"], made["select-b"], made["uboot_a"]):
        assert LOAD in data
    assert declaration.NAND.load == LOAD
    # Cannoli's five images, each by the table of its own
    assert declaration.NAND.recipes == cannoli_build.RECIPES
    assert declaration.NAND.load == cannoli_build.LOAD
    # The rooted bootloader is padded as stock's volume is, the others with zeros
    assert made["uboot_a"].endswith(b"\xff")
    assert made["access"].endswith(bytes(4))
    assert declaration.NAND.recipes["uboot_b"] == "recovery-b"
    assert declaration.NAND.recipes["uboot_a"] == "root-a"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            ["backup", "--device", "cheesecake"],
            "cheesecake takes unlock and stock only; see docs/cheesecake.md",
        ),
        (
            ["short", "--device", "cheesecake"],
            "is not shorted: its unlock starts in its bootloader's USB loader",
        ),
        (
            ["unlock", "--device", "cheesecake", "--overlay", "nowhere.zip"],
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
    ota = BUILDS[declaration.CHEESECAKE][declaration.BUILD]
    assert ota.name == "update-kindle-cheesecake-NS65751_user_8888_0013759592580.bin"
    assert ota.url == (
        "https://d1s31zyz7dcc2d.cloudfront.net/2026/11/25/"
        "fc9f017d-f6c9-4bb7-afc4-72b33d68d48a/" + ota.name
    )
    assert ota.sha256 == (
        "5f6b55675734d9541ba745a528192e69b0a2ad88a3dd0f943d1768d85630e0f0"
    )
    # None of the six is marked verified, as `stock` has put no build back on a
    # Cheesecake, though rooted 8349 has run on one
    assert not [
        each for each in BUILDS[declaration.CHEESECAKE].values() if each.verified
    ]
    assert main.fireos_version(build="8888", name=ota.name) == "6575.1"
    # Every build starts stock with adb off: `init.fosflags.sh` is one file in all six
    assert declaration.CONFIG.adb_off_builds == frozenset(
        BUILDS[declaration.CHEESECAKE]
    )


def test_the_plan_names_what_is_written_in_the_order_it_is_written() -> None:
    plan = declaration.BL2_CHEESECAKE_V1_0_0.plan
    assert [type(step).__name__ for step in plan] == [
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
    # TWRP goes to slot B with the bootloader that boots it, as on Cannoli. A unit on
    # older firmware is brought up to the build's before the backup, and no bootloader
    # is written but that one and the rooted one in slot A.
    assert [(s.image, s.product) for s in plan if isinstance(s, LoadRam)] == [
        ("access", "cheesecake"),
        ("select-a", declaration.BCB),
        ("select-b", declaration.BCB),
        ("select-a", declaration.BCB),
    ]
    assert [s.target for s in plan if isinstance(s, FastbootFlash)] == [
        "boot_b",
        "uboot_b",
    ]
    assert [s.target for s in plan if isinstance(s, Write)] == [
        "system_a",
        "boot_a",
        "uboot_a",
    ]
    assert declaration.NAND.prerequisites == declaration.FIRMWARE
    assert declaration.NAND.order == declaration.ORDER
    assert declaration.BL2_CHEESECAKE_V1_0_0.name == "bl2-cheesecake-v1.0.0"
    assert declaration.BL2_CHEESECAKE_V1_0_0.source is declaration.RECOVERY
    files = declaration.BL2_CHEESECAKE_V1_0_0.files
    assert set(files) == {"adbd", "tools", "ubivol"}
    assert files["adbd"] is declaration.ADBD
    assert files["tools"] is declaration.TOOLS
    assert files["ubivol"] is declaration.UBIVOL
    # All four come from Cheesecake's own release, none from Cannoli's or Brownie's
    for each in (declaration.RECOVERY, *files.values()):
        assert each.url.startswith(declaration.TREE + declaration.RELEASE)
        assert "cannoli" not in each.url
        assert "brownie" not in each.url
        assert len(each.sha256) == 64
        assert each.size
        assert each.name in each.url
        assert each.verified is False


def test_the_recovery_loader_is_the_slot_hook_and_boots_slot_b_s_recovery() -> None:
    # Written to uboot_b and started by the bootloader, as Cannoli's is. On a Brownie
    # the bootloader did not run what was written there, which is why Brownie's is
    # started in the RAM; on the one Cheesecake that ran the unlock, on 2026-12-16, the
    # bootloader did run it. It answers boot mode 8, where
    # stock U-Boot starts the active slot's recovery, and boots slot B's out of UBI.
    recovery = json.loads((declaration.NAND.assets / "recovery-b.json").read_text())
    select = json.loads((declaration.NAND.assets / "select-a.json").read_text())
    changes = recovery["changes"]
    assert [change["offset"] for change in changes] == [
        GET_BOOTMODE,
        0x257A0,
        0x257A8,
        0x3F130,
        0x3F139,
        0x3F140,
        0x3F154,
        0x3F2E4,
        0x3F2EC,
        0x454E0,
        0x4557C,
        0x664B0,
        0xA684D,
        0xA6958,
        STRINGS,
    ]
    assert changes[0]["new"] == "00018052c0035fd6"  # mov w0, #8; ret
    assert changes[8:10] == select["changes"][2:4]  # the branch and the access patch
    strings = bytes.fromhex(changes[-1]["new"])
    name, fastboot, ram, marker, again, ubi, *rest = strings.split(b"\0")
    assert (name, fastboot, marker, again) == (
        b"cheesecake-b-uboot",
        b"fastboot usb 0",
        b"cheesecake-lgoprb-v4-?",
        b"fastboot usb 0",
    )
    assert not any(rest)

    def where(string: bytes) -> int:
        return STRINGS + strings.index(string)

    # bootcmd reads slot B's recovery out of UBI to the address it boots, with a size
    # for firebreak to fill in, and holds the Echo in fastboot if that returns; what
    # stock ran after its own command line is not run. A change gives the adrp whole,
    # and the add but for its last byte, which is stock's.
    boot = bytes.fromhex(changes[1]["new"])
    assert named(
        [
            int.from_bytes(boot[:4], "little"),
            int.from_bytes(boot[4:] + b"\x91", "little"),
        ],
        0,
        0x257A0,
    ) == where(ubi)
    assert ubi == (
        b"setenv initrd_high 48000000;"
        + LOAD
        + b"bootm 41000000#"
        + declaration.NAND.recovery_config.rstrip(b"\0")
        + b";fastboot usb 0"
    )
    assert changes[2]["new"] == "1f2003d5"  # nop
    # `fastboot boot` keeps the command line that boots what the host loaded into RAM,
    # and what ran after it is the hook's: the handler that went on past it returns.
    # Here the add's first byte and its last are stock's.
    add = b"\x00" + bytes.fromhex(changes[4]["new"]) + b"\x91"
    assert named(
        [*words(changes[3]), int.from_bytes(add, "little")],
        0,
        0x3F130,
    ) == where(ram)
    assert ram.startswith(b"setenv initrd_high 48000000;cp.b ")
    assert changes[5]["new"] == "1f2003d5"  # nop
    assert reached(words(changes[6]), 0, 0x3F154) == HOOK
    # getvar product answers the recovery loader's own marker
    assert named([*words(changes[7]), *words(changes[8])], 0, 0x3F2E4) == where(marker)
    assert reached(words(changes[8]), 0, 0x3F2EC) == FASTBOOT_OKAY
    assert changes[11]["new"] == "c0035fd6"  # ret
    hook = words(changes[10])
    assert len(hook) == 16
    assert hook[:2] == [0x52800000, 0xD65F03C0]  # the access loader's patch
    assert reached(hook, 3, 0x4557C) == RUN_COMMAND
    assert hook[4:6] == [0x7100001F, 0x1A9F17E0]  # cmp w0, #0; cset w0, eq
    assert hook[6] == 0x1100C000
    assert named(hook, 7, 0x4557C) == where(marker)
    assert hook[9] == 0x39000000 | marker.index(b"?") << 10 | 1 << 5
    assert named(hook, 10, 0x4557C) == where(marker) + len(marker) + 1
    assert hook[12] == 0x52800001
    assert reached(hook, 13, 0x4557C) == RUN_COMMAND
    assert hook[14:] == [0xA8C17BFD, 0xD65F03C0]
    # loadcfg boots slot B, and no longer asks for a configuration by name
    assert bytes.fromhex(changes[12]["new"]).rstrip(b" ") == (
        b"boot_b 0xcb6000;iminfo ${loadaddr}"
    )
    assert changes[13]["new"] == "20" * 11
    assert declaration.NAND.recovery_config == b"cheesecake-pvt-recovery\0"
    assert recovery["image_size"] == declaration.NAND.stock["uboot_a"][0] == 995328


def test_the_repack_edits_cheesecake_s_fstab_and_names_it(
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
    assert checks["fstab.mt8519"] == FSTAB.replace(b"wait,verify,", b"wait,")
    assert "fstab.mt8512" not in checks
    assert set(repack.EDITED) - {"fstab.mt8512"} < set(checks)
    assert (
        repack.edited("fstab.mt8519", FSTAB, declaration.NAND.fstab)
        == checks["fstab.mt8519"]
    )


def test_the_repack_image_may_not_exceed_cheesecake_s_stock_system(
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


def test_the_restore_puts_the_otas_stock_images_back_on_both_slots(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    aimed(cannoli, monkeypatch, "stock")
    echo, loader = rig
    echo.holds.update({"boot_b": b"TWRP", "uboot_b": b"the recovery loader"})
    cannoli.stage_restore()
    assert cannoli.asked == [cannoli.stock_write(build=declaration.BUILD)]
    assert echo.named == ["cheesecake"]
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
    # The Echo already carries the build's bootloader in each of its four partitions:
    # each is dumped and compared, and none is written or asked about
    assert [action for action in echo.actions if action[:1] == ("dump_image",)] == [
        ("dump_image", name) for name in declaration.BRHGPTLK
    ]
    # The eFuse check reads every volume the bootloader checks, as far as it is used,
    # before anything is written: what each holds declares no more than the build's
    # image of its kind does
    volumes = echo.volumes()
    checked = [name for names in declaration.ROLLBACK.values() for name in names]
    reads = [action for action in echo.actions if action[:1] == ("head",)]
    assert reads == [("head", name, volumes[name].used) for name in checked]
    first = next(
        index for index, action in enumerate(echo.actions) if action[:1] == ("write",)
    )
    assert all(echo.actions.index(read) < first for read in reads)
    assert ("helper", "ubivol.img") in echo.actions
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


def test_the_root_stage_backs_up_repacks_writes_slot_a_and_selects_it(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    repacked = repacking(monkeypatch, tmp_path)
    echo, loader = rig
    echo.holds["boot_b"] = b"twrp"
    cannoli.stage_root()
    # The Echo carries the build's bootloader already, so there is nothing one-way and
    # nothing to ask of it; the build is asked about first, as no Cheesecake has run it
    assert cannoli.asked == [FIRST.format("8888")]
    assert echo.named == ["cheesecake"]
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
    # The bootloader is compared first and written nowhere, as the Echo carries the
    # build's
    assert [action for action in echo.actions if action[:1] == ("dump_image",)] == [
        ("dump_image", name) for name in declaration.BRHGPTLK
    ]
    label = "bl2-cheesecake-v1.0.0 " + declaration.RECOVERY.sha256[:12]
    assert ("backup", f"cheesecake-{SERIAL}", label) in echo.actions
    assert loader.actions == [
        ("ram", "select-a", declaration.BCB),
        ("fastboot", "reboot"),
    ]


@pytest.mark.usefixtures("rig")
def test_the_root_stage_refuses_a_unit_that_still_needs_the_upgrade(
    rig: tuple[Echo, Loader],
) -> None:
    echo, _ = rig
    echo.holds["scp_a"] = b"the 2022 SCP"
    with pytest.raises(FatalError, match="needs the 8888 upgrade first"):
        cannoli.stage_root()
    assert not echo.written()


def test_the_rooted_bootloader_s_device_tree_pins_the_button_s_bus() -> None:
    # The hook reads a button over the fourth I2C bus, which stock's tree
    # leaves alone: its pins are muxed to it and pulled up, and the bus is enabled, as
    # Cannoli's tree has them. Everything else in the tree is stock's own.
    root = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    change = root["changes"][-1]
    assert change["offset"] == DTB + 14  # the low half of the strings block's offset
    # The change stops a byte short of the strings block: that byte, the NUL that
    # ends the block, is stock's own.
    blob = bytes(14) + bytes.fromhex(change["new"]) + b"\0"
    reserved = struct.unpack_from(">I", blob, 16)[0]
    size_strings, size_struct = struct.unpack_from(">2I", blob, 32)
    strings = int.from_bytes(blob[14:16], "big")
    assert reserved + 16 + size_struct == strings  # one reservation, and it is empty
    assert strings + size_strings == len(blob)
    tree = flattened(blob)
    added = "/pinctrl@10005000/cheesecake-button-i2c4"
    assert [path for path in tree if "cheesecake" in path] == [
        added,
        added + "/mux",
        added + "/conf",
    ]
    pins = tree[added]
    assert pins["phandle"] == pins["linux,phandle"] == struct.pack(">I", 10)
    # Its mux to the bus and its pins' configuration, as Cannoli's tree has them
    assert tree[added + "/mux"] == {"function": b"i2c\0", "groups": b"i2c4\0"}
    assert tree[added + "/conf"] == {
        "bias-pull-up": b"",
        "input-enable": b"",
        "pins": b"SDA4\0SCL4\0",
    }
    bus = tree["/i2c@11008000"]
    assert bus["compatible"] == b"mediatek,mt8519-i2c\0"
    assert bus["status"] == b"okay\0"
    assert bus["pinctrl-names"] == b"default\0"
    assert bus["pinctrl-0"] == pins["phandle"]
    # The bus behind the display's LED drivers keeps the pins stock gives it
    assert tree["/i2c@10019000"]["pinctrl-0"] == struct.pack(">I", 4)


def test_the_rooted_bootloader_s_hook_is_cannoli_s_at_cheesecake_s_addresses() -> None:
    # Written to uboot_a by the route's own second stage. Stock's command
    # dispatcher is left unchecked and its kernel command line says verity is
    # disabled; a call stock makes at boot for the active slot goes to a hook that
    # reads a button of the Echo's over the fourth I2C bus and, while it is held,
    # gives stock's own boot command the one that boots slot B's recovery. The hook
    # is Cannoli's source, linked against Cheesecake's own U-Boot: where the
    # functions it calls lie is what differs.
    root = json.loads((declaration.NAND.assets / "root-a.json").read_text())
    changes = root["changes"]
    # The call that asks for the active slot, the access loader's patch, the kernel
    # command line's format, the long help that gives its place to the hook, and the
    # device tree from the strings block's offset on.
    assert [change["offset"] for change in changes] == [
        0x17C74,
        0x454E0,
        0xBAD62,
        BUTTONS,
        DTB + 14,
    ]
    assert changes[1]["new"] == "00008052c0035fd6"
    assert reached(words(changes[0]), 0, 0x17C74) == BUTTONS + 0x50
    assert bytes.fromhex(changes[2]["new"]).rstrip(b" ") == (
        b"%s root=%s rootfstype=squashfs androidboot.veritymode=disabled"
    )
    planted = bytes.fromhex(changes[3]["new"])
    assert planted[:0x50] == NOTICE.ljust(0x50, b"\0")
    start = BUTTONS + 0x50
    code = words({**changes[3], "new": planted[0x50 : 0x50 + 82 * 4].hex()})
    # The stock functions it calls, where Cheesecake's U-Boot has them: the active
    # slot, then the fourth I2C bus at address 0xf0, one byte, read twice with a pause
    for at, name in (
        (5, "stock_get_active"),
        (17, "stock_i2c_get_chip_for_bus"),
        (24, "stock_dm_i2c_read"),
        (31, "stock_udelay"),
        (36, "stock_dm_i2c_read"),
        (54, "stock_env_set"),
    ):
        assert reached(code, at, start) == STOCK[name] - LOADED, name
    assert [code[at] for at in (12, 13, 14, 21, 23)] == [
        0x52800080,  # mov w0, #4
        0x52800101,  # mov w1, #0xf0
        0x52800022,  # mov w2, #1
        0x52801E01,  # mov w1, #0xf0
        0x52800023,  # mov w3, #1
    ]
    # Where it writes: the state, where the two readings of the byte go, and the
    # variable stock's boot command asks for with the command it is given.
    for at, offset in ((7, 0x16E), (28, 0x168), (39, 0x16B), (52, 0x170), (53, 0x179)):
        assert adr(code[at], at, start) == start + offset, at
    # getvar product answers the marker
    assert adr(code[80], 80, start) == start + 0x158
    assert reached(code, 81, start) == STOCK["stock_fastboot_okay"] - LOADED
    tail = planted[0x50 + 4 * len(code) :]
    assert tail[:122] == (
        b"0123456789abcdef"
        b"cheesecake-keys-??-??-?\0"
        b"mtk_boot\0"
        b"mw.l ${loadaddr} 0 1;ubi read ${loadaddr} boot_b;bootm ${loadaddr};reset\0"
    )
    assert not any(tail[122:])
    # The state stock keeps a recovery for: beyond the payload, in U-Boot's own data
    assert adr(code[59], 59, start) == STOCK["stock_recovery_cache"] - LOADED
    assert root["image_size"] == declaration.NAND.limits["uboot_b"] == 0xFC000


def test_the_route_tables_cheesecake_with_a_stale_state_to_upgrade_from() -> None:
    unlock = declaration.BL2_CHEESECAKE_V1_0_0
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(route, monkeypatch, "fireos6")
        assert cannoli.nand() is declaration.NAND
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
        # TWRP on a unit on older firmware runs the upgrade first: nine volumes and the
        # bootloader's four partitions, as Cannoli's thirteen, and then the root stage
        # in the same recovery
        assert table[State.STALE_TWRP].needs == (
            route.ota_build,
            unlock.files["ubivol"],
        )
        assert table[State.STALE_TWRP].run is cannoli.stage_upgrade
        assert table[State.STALE_TWRP].steps == 13
        assert table[State.STALE_TWRP].then == State.UNLOCKED_TWRP
        assert table[State.UNLOCKED_TWRP].needs == (
            route.ota_build,
            unlock.files["adbd"],
            unlock.files["tools"],
            unlock.files["ubivol"],
        )
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_root
        assert table[State.UNLOCKED_TWRP].steps == 7
        assert table[State.NONE].steps == 6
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
        assert table[State.STALE_TWRP].run is cannoli.stage_upgrade
        assert table[State.UNLOCKED_TWRP].run is cannoli.stage_restore
        assert table[State.UNLOCKED_TWRP].then == State.STOCK_BOOTED
        assert table[State.UNLOCKED_TWRP].steps == 8
        assert table[State.UNLOCKED_BOOTED].run is cannoli.stage_loader


def test_the_shipped_loader_tables_name_the_stock_payload() -> None:
    assets = declaration.NAND.assets
    tables = sorted(path.stem for path in assets.glob("*.json"))
    assert tables == ["access", "recovery-b", "root-a", "select-a", "select-b"]
    assert sorted(declaration.NAND.recipes) == [
        "access",
        "select-a",
        "select-b",
        "uboot_a",
        "uboot_b",
    ]
    assert set(tables) == set(declaration.NAND.recipes.values())
    # Each image's size: Cannoli's, as the volumes they go to are Cannoli's, which the
    # one Cheesecake that ran the unlock reported on 2026-12-16. The recovery loader's
    # is the size of stock's own U-Boot image.
    sizes = {
        "access": 1980032,
        "recovery-b": 995328,
        "root-a": 1032192,
        "select-a": 1982464,
        "select-b": 1982464,
    }
    for name in tables:
        recipe = json.loads((assets / f"{name}.json").read_text())
        assert set(recipe) == {
            "changes",
            "image_size",
            "patched_payload_sha256",
            "stock_payload_sha256",
        }
        # The U-Boot payload inside every build's OTA, as each table was made for it
        assert recipe["stock_payload_sha256"] == declaration.PAYLOAD
        assert len(recipe["patched_payload_sha256"]) == 64
        for change in recipe["changes"]:
            old, new = bytes.fromhex(change["old"]), bytes.fromhex(change["new"])
            assert len(old) == len(new) > 0
            assert old != new
            assert 0 <= change["offset"] < 990008 - len(new)
        assert recipe["image_size"] == sizes[name]
    assert declaration.NAND.stock["uboot_a"][0] <= declaration.NAND.limits["uboot_b"]


def test_the_slot_loader_is_cannoli_s_hook_at_cheesecake_s_addresses() -> None:
    select = json.loads((declaration.NAND.assets / "select-a.json").read_text())
    access = json.loads((declaration.NAND.assets / "access.json").read_text())
    changes = select["changes"]
    # The call at boot that stock gives run_command, getvar product, the access
    # loader's patch, the hook in run_command's body, the strings.
    assert [change["offset"] for change in changes] == [
        0x1826C,
        0x3F2E4,
        0x3F2EC,
        0x454E0,
        0x4557C,
        STRINGS,
    ]
    assert changes[3] == access["changes"][0]
    assert access["changes"] == [
        {"new": "00008052c0035fd6", "offset": 0x454E0, "old": "fd7bbfa9fd030091"}
    ]
    command, fastboot, marker, *rest = bytes.fromhex(changes[-1]["new"]).split(b"\0")
    assert command == b"bcb write 15 7 1 14 7 1"  # stock's own values: slot A active
    assert fastboot == b"fastboot usb 0"
    assert not any(rest)
    assert marker == declaration.BCB[:-1].encode() + b"?"
    at = STRINGS + len(command) + 1
    # Only the call's low half is written, its high half being stock's: the whole is a
    # bl to the hook.
    call = 0x94000000 | int.from_bytes(bytes.fromhex(changes[0]["new"]), "little")
    assert reached([call], 0, 0x1826C) == HOOK
    hook = words(changes[4])
    assert len(hook) == 19
    assert hook[:2] == [0x52800000, 0xD65F03C0]  # what the access loader is given
    # The command, run by stock's run_command; whether it returned 0 becomes a
    # character of the marker, which getvar product then answers.
    assert named(hook, 3, 0x4557C) == STRINGS
    assert hook[5] == 0x52800001  # mov w1, #0
    assert reached(hook, 6, 0x4557C) == RUN_COMMAND
    assert hook[7:9] == [0x7100001F, 0x1A9F17E0]  # cmp w0, #0; cset w0, eq
    assert hook[9] == 0x1100C000  # add w0, w0, #0x30
    assert named(hook, 10, 0x4557C) == at + len(fastboot) + 1  # the marker
    assert hook[12] == 0x39000000 | 15 << 10 | 1 << 5  # strb w0, [x1, #15]
    assert named(hook, 13, 0x4557C) == at
    assert hook[15] == 0x52800001
    assert reached(hook, 16, 0x4557C) == RUN_COMMAND
    assert hook[17:] == [0xA8C17BFD, 0xD65F03C0]
    product = words(changes[1]) + words(changes[2])
    assert named(product, 0, 0x3F2E4) == at + len(fastboot) + 1
    assert reached(product, 2, 0x3F2E4) == FASTBOOT_OKAY


@pytest.mark.usefixtures("rig")
def test_the_state_names_what_a_cheesecake_is_doing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cannoli, "adb_state", lambda: "device")
    said = {
        "getprop ro.adb.secure": "0",
        "getprop ro.product.device": "cheesecake",
        "id -u": "0",
    }
    monkeypatch.setattr(
        cannoli, "adb_shell", lambda *, command, **_: said.get(command, "")
    )
    assert cannoli.state() == State.UNLOCKED_BOOTED
    said["getprop ro.product.device"] = (
        "cannoli"  # another Echo is not a rooted Cheesecake
    )
    assert cannoli.state() == State.BOOTED
    said["getprop sys.boot_completed"] = "1"
    assert cannoli.state() == State.STOCK_BOOTED


def test_the_stock_pins_are_the_hashes_of_the_otas_partitions() -> None:
    with (ROOT / "firebreak/devices/cheesecake-partitions.csv").open() as source:
        rows = list(csv.reader(source))
    # Each build's table carries what its OTA holds for every volume the route writes;
    # slot B's firmware volumes take the image of slot A's
    for build in BUILDS[declaration.CHEESECAKE]:
        surveyed = {
            row[3]: (int(row[4]), row[5])
            for row in rows[1:]
            if row[2] == f"Fire OS 6 {build}"
        }
        assert len(surveyed) == 14
        stock = declaration.nand(build=build).stock
        for volume, image in declaration.NAND.images.items():
            held = stock[volume] if volume in stock else stock[volume[:-2] + "_a"]
            assert held == surveyed[image.removesuffix(".img")], build
        # One bootloader image in the build, which each of its four partitions takes
        for name in declaration.BRHGPTLK:
            assert stock["brhgptlk"] == surveyed[name], build
    assert declaration.NAND.bootloader == declaration.BRHGPTLK
    newest = {
        row[3]: (int(row[4]), row[5]) for row in rows[1:] if row[2] == "Fire OS 6 8888"
    }
    # The firmware a unit must carry for the route to root it where it stands is the
    # newest build's, in the four volumes the route reads to tell
    assert set(declaration.FIRMWARE) == {"mcupm_a", "scp_a", "tee1", "tee2"}
    assert {
        name: newest[declaration.NAND.images[name].removesuffix(".img")]
        for name in declaration.FIRMWARE
    } == declaration.FIRMWARE
    assert declaration.NAND.system_limit == newest["system"][0] == 131088384
    # Slot B's sizes: Cannoli's, which the one Cheesecake that ran the unlock reported
    # on 2026-12-16. The recovery, packed into the stock boot image with TWRP's ramdisk,
    # has to fit under the first.
    assert declaration.NAND.limits["boot_b"] == declaration.NAND.boot_limit == 0xD0B000
    assert newest["boot"][0] <= declaration.NAND.boot_limit < 2 * newest["boot"][0]
    assert declaration.NAND.limits["uboot_b"] == 0xFC000
    assert declaration.NAND.stock["uboot_a"][0] <= declaration.NAND.limits["uboot_b"]
    assert declaration.NAND.key[0].bit_length() == 2048
    assert declaration.NAND.key[1] == 65537
    assert declaration.NAND.key != cannoli_build.KEY


def test_the_tables_differ_from_cannoli_s_and_brownie_s_where_the_echos_do() -> None:
    mine = declaration.NAND
    with pytest.MonkeyPatch.context() as monkeypatch:
        aimed(cannoli, monkeypatch, "fireos6")
        assert cannoli.nand() is mine
        monkeypatch.setattr(name="target", target=route.ARGUMENTS, value="")
        cannolis = cannoli.nand()
        monkeypatch.setattr(
            name="target",
            target=route.ARGUMENTS,
            value=TARGETS[BROWNIE]["fireos6"],
        )
        browns = cannoli.nand()
    # Cannoli's SoC, and so its fstab and its init file; Brownie's are another SoC's
    assert mine.fstab == cannolis.fstab == "fstab.mt8519" != browns.fstab
    assert mine.ramdisk_rc == cannolis.ramdisk_rc == "init.recovery.mt8519.rc"
    assert mine.recovery_config == b"cheesecake-pvt-recovery\0"
    assert cannolis.recovery_config != mine.recovery_config
    # An upgrade, as Cannoli's, from the same four volumes: a unit on older firmware is
    # brought up to the build's, and the bootloader's four partitions are written where
    # they differ, after a question of the table's own
    assert set(mine.prerequisites) == set(cannolis.prerequisites)
    assert mine.prerequisites != cannolis.prerequisites
    assert mine.order == (
        "system_a",
        "boot_a",
        "uboot_a",
        "mcupm_a",
        "mcupm_b",
        "scp_a",
        "scp_b",
        "tee1",
        "tee2",
    )
    assert set(cannolis.order) - set(mine.order) == set()
    assert mine.bootloader == cannolis.bootloader
    assert mine.bootloader_ask == declaration.BOOTLOADER != cannolis.bootloader_ask
    assert mine.efuse_ask == declaration.EFUSE != ""
    # The launch firmware of no Cheesecake has been read, so none is named
    assert mine.launch == {}
    assert cannolis.launch
    assert mine.images == {
        "boot_a": "boot.img",
        "mcupm_a": "mcupm.img",
        "mcupm_b": "mcupm.img",
        "scp_a": "scp.img",
        "scp_b": "scp.img",
        "system_a": "system.img",
        "tee1": "tee1.img",
        "tee2": "tee2.img",
        "uboot_a": "uboot.img",
    }
    assert mine.made.name == "cheesecake-made"
    assert mine.parts.name == "cheesecake-parts-8888"
    assert mine.assets.name == "cheesecake"
    assert mine.product == "cheesecake"
    # Every Cheesecake build's boot image has been surveyed, so the unlock reads which
    # one the Echo holds, as Cannoli's does
    assert mine.boot is declaration.BOOT
    # Cheesecake's bootloader carries Cannoli's checks, and the route writes every kind
    assert mine.rollback == cannoli.ROLLBACK
    # Cannoli's five loaders over Cannoli's layout, with its boot command and its
    # volume's size, from Cheesecake's own U-Boot under its own key
    assert mine.recipes == cannoli_build.RECIPES
    assert mine.load == cannoli_build.LOAD
    assert mine.boot_limit == cannolis.boot_limit
    assert mine.key != cannolis.key
    assert mine.key != browns.key


def test_the_two_slot_loaders_differ_in_stock_s_own_bcb_write_alone() -> None:
    assets = declaration.NAND.assets
    first = json.loads((assets / "select-a.json").read_text())
    second = json.loads((assets / "select-b.json").read_text())
    assert first["stock_payload_sha256"] == second["stock_payload_sha256"]
    assert first["patched_payload_sha256"] != second["patched_payload_sha256"]
    assert first["image_size"] == second["image_size"]
    assert len(first["changes"]) == len(second["changes"])
    for a, b in zip(first["changes"], second["changes"], strict=True):
        assert a["offset"] == b["offset"]
        assert a["old"] == b["old"]
        if a["offset"] != STRINGS:
            assert a == b
    # Slot A active and slot B left untried; then the other way round, as stock's own
    # `bcb write` takes each
    writes = [
        bytes.fromhex(table["changes"][-1]["new"]).split(b"\0")[0]
        for table in (first, second)
    ]
    assert writes == [b"bcb write 15 7 1 14 7 1", b"bcb write 14 7 1 15 7 0"]


def test_the_udev_rules_reach_the_bootloader_the_loader_and_both_adbs() -> None:
    rules = (ROOT / "contrib/73-cheesecake.rules").read_text().splitlines()
    bootloader = 'ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000"'
    serial = 'ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000"'
    # U-Boot's own fastboot gadget, in Cheesecake's U-Boot payload, and the one
    # of rooted Fire OS, which its own init.project.rc sets
    fastboot = 'ATTR{idVendor}=="1949", ATTR{idProduct}=="0670"'
    rooted = 'ATTR{idVendor}=="1949", ATTR{idProduct}=="0678"'
    gadget = 'ATTR{idVendor}=="18d1", ATTR{idProduct}=="d001"'
    assert sum(bootloader in line for line in rules) == 1
    assert sum(serial in line for line in rules) == 1
    assert sum(fastboot in line for line in rules) == 1
    assert sum(rooted in line for line in rules) == 1
    assert sum(gadget in line for line in rules) == 1
    assert len(rules) == 5
    # Cannoli's, line for line, but for the loader's and rooted Fire OS's own two
    cannolis = (ROOT / "contrib/73-cannoli.rules").read_text().splitlines()
    assert rules == [
        line.replace('ATTR{idProduct}=="0660"', 'ATTR{idProduct}=="0670"').replace(
            'ATTR{idProduct}=="0668"', 'ATTR{idProduct}=="0678"'
        )
        for line in cannolis
    ]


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
    # The default build: rooted on its own images, which is asked about first, as
    # no Cheesecake has run them
    assert cannoli.installed_build(echo) == declaration.BUILD
    assert reads == ["boot_a"]
    assert cannoli.rooted_build(echo) == declaration.BUILD
    assert cannoli.asked == [FIRST.format("8888")]


@pytest.mark.usefixtures("rig")
def test_the_upgrade_asks_about_the_efuse_before_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.holds["scp_a"] = b"the 2022 SCP"
    asked: list[str] = []

    def declining(*, what: str, **_: object) -> None:
        asked.append(what)
        raise FatalError(message="declined")

    monkeypatch.setattr(cannoli, "confirm", declining)
    with pytest.raises(FatalError, match="declined"):
        cannoli.stage_upgrade()
    assert asked == [declaration.EFUSE]
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_the_upgrade_refuses_a_bootloader_declaring_more_before_it_asks() -> None:
    # The bootloader burns its own version upward, so 8888's is not written over one
    # that declares more: nothing is written and nothing is asked
    echo = cannoli.Recovery()
    echo.holds["scp_a"] = b"the 2022 SCP"
    echo.holds["brhgptlk_0"] = b"NANDCFG!2 a bootloader no survey has read"
    with pytest.raises(
        FatalError,
        match="Fire OS 8888's bootloader declares anti-rollback version 1, below the 2",
    ):
        cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_the_upgrade_refuses_a_unit_missing_a_volume_before_it_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    volumes = Echo.volumes()
    del volumes["tee2"]
    monkeypatch.setattr(echo, "volumes", lambda: volumes)
    with pytest.raises(FatalError, match="8888 upgrade volumes are missing"):
        cannoli.stage_upgrade()
    assert cannoli.asked == []


@pytest.mark.usefixtures("rig")
def test_the_upgrade_refuses_newer_firmware_before_it_asks_about_the_efuse() -> None:
    # A unit whose TEE is past 8888's is not one the upgrade is for: 8888's TEE would
    # be refused on the first boot, so nothing is written and nothing is asked
    echo = cannoli.Recovery()
    echo.holds["scp_a"] = b"the 2022 SCP"
    echo.holds["tee1"] = FIT + b"2 a TEE no survey has read"
    with pytest.raises(
        FatalError,
        match="Fire OS 8888's TEE declares anti-rollback version 1, below the 2",
    ):
        cannoli.stage_upgrade()
    assert cannoli.asked == []
    assert not echo.written()


@pytest.mark.usefixtures("rig")
def test_the_upgrade_says_nothing_of_the_efuse_where_nothing_would_burn(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A unit whose every image already declares what 8888's does: the eFuse is raised
    # by none of them, and the last line says so by not saying it burns
    echo, _ = rig
    said: list[str] = []
    monkeypatch.setattr(cannoli, "passed", lambda *, message: said.append(message))
    for name in declaration.ORDER[3:]:
        echo.holds[name] = FIT + b"1 the firmware it held"
    cannoli.stage_upgrade()
    assert said == ["Firmware upgraded to 8888"]


@pytest.mark.usefixtures("rig")
def test_the_upgrade_writes_nine_volumes_in_order_then_only_the_bootloader_that_differs(
    rig: tuple[Echo, Loader], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A unit on the launch firmware, with stock aimed at another build however: the
    # upgrade brings it to the default build, firmware and bootloader. None of what it
    # held declares a version firebreak can read, so the first boot may burn the eFuse
    echo, _ = rig
    firmware = declaration.ORDER[3:]
    echo.holds.update({name: b"the 2022 " + name.encode() for name in firmware})
    echo.holds.update(dict.fromkeys(declaration.BRHGPTLK, b"the 2022 bootloader"))
    echo.holds["brhgptlk_1"] = (declaration.NAND.parts / "brhgptlk_1.img").read_bytes()
    said: list[str] = []
    monkeypatch.setattr(cannoli, "passed", lambda *, message: said.append(message))
    aimed(cannoli, monkeypatch, "stock")
    monkeypatch.setattr(name="build", target=cannoli.ARGUMENTS, value="8349")
    cannoli.STALE[SERIAL] = True
    cannoli.stage_upgrade()
    assert cannoli.asked == [declaration.EFUSE]
    # Nothing more is asked of the bootloader, as on Cannoli: the eFuse question
    # covers it
    assert echo.written() == [
        *declaration.ORDER,
        "brhgptlk_0",
        "brhgptlk_2",
        "brhgptlk_3",
    ]
    for name in (*declaration.ORDER, *declaration.BRHGPTLK):
        image = declaration.NAND.images.get(name, name + ".img")
        assert echo.holds[name] == (declaration.NAND.parts / image).read_bytes()
    assert said == ["Firmware upgraded to 8888; the eFuse burns on the first boot"]
    # Each raw partition is dumped and compared before any of them is written, after
    # the volumes
    dumps = [action for action in echo.actions if action[:1] == ("dump_image",)]
    assert dumps == [("dump_image", name) for name in declaration.BRHGPTLK]
    last = echo.actions.index(("write", "tee2", "tee2.img", None))
    assert all(echo.actions.index(dump) > last for dump in dumps)
    assert ("raw_head", "brhgptlk_3", cannoli.BOOTLOADER_BYTES) in echo.actions
    assert ("helper", "ubivol.img") in echo.actions
    assert ("unmounted", frozenset(declaration.ORDER)) in echo.actions
    assert SERIAL not in cannoli.STALE
    assert cannoli.stale(echo) is False


def test_the_usb_init_is_cannoli_s_but_for_the_echo_s_name() -> None:
    # Read on a Cannoli and on a Brownie: the Echo's kernel has no `mt_usb` device, and
    # adb enumerates without it, as `18d1:d001`, with the gadget bound by name. What is
    # Cheesecake's here is the name, and it ran on the one Cheesecake, on 2026-12-16,
    # as `Cheesecake-TWRP`.
    usb = (declaration.NAND.assets / "usb.rc").read_text()
    cannolis = (cannoli_build.ASSETS / "usb.rc").read_text()
    assert usb == cannolis.replace("Cannoli-TWRP", "Cheesecake-TWRP").replace(
        "cannoli-usb-bind", "cheesecake-usb-bind"
    )
    assert "mt_usb" not in usb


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
            raise FatalError(message=f"Cheesecake {ubi.FAILED}")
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
@pytest.mark.parametrize(
    argnames=("platform", "driver"),
    argvalues=[("darwin", False), ("linux", False), ("win32", True)],
)
def test_waiting_for_twrp_says_what_the_display_does_and_what_twrp_is_on_usb(
    *,
    capsys: pytest.CaptureFixture[str],
    driver: bool,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    # Cheesecake has a clock display where its Echos have a ring or nothing, and the one
    # that has run this recovery showed nothing on it: the wait says only what is known
    # of it.
    monkeypatch.setattr(cannoli.sys, "platform", platform)
    REAL_WAIT(cannoli.Recovery())
    said = " ".join(capsys.readouterr().out.split())
    assert "nothing in this recovery drives the clock display" in said
    assert "no sign of a boot loop" in said
    assert "ring" not in said
    assert (
        "TWRP is on USB as 18d1:d001, Cheesecake-TWRP, which is not an Amazon device"
        in said
    )
    assert ("Windows can need a driver for it" in said) is driver


def words(change: dict) -> list[int]:
    # A change's replacement bytes, as the instructions they are.
    data = bytes.fromhex(change["new"])
    return [
        int.from_bytes(data[at : at + 4], "little") for at in range(0, len(data), 4)
    ]
