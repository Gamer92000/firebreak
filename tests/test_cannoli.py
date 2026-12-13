from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import types
import zipfile
from typing import TYPE_CHECKING

import pytest
from conftest import FASTBOOT_SAID

from firebreak import cannoli, identify, overlay, route, ubi
from firebreak.devices import BISCUIT, TARGETS
from firebreak.devices import cannoli as declaration
from firebreak.plugin import Write
from firebreak.states import State
from firebreak.ui import FatalError, again, this_command

if TYPE_CHECKING:
    import collections.abc
    import pathlib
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

    def raw_carries(self, partition: str, image: pathlib.Path) -> bool:
        self.actions.append(("dump_image", partition))
        return self.holds.get(partition, b"") == image.read_bytes()

    def remote_digest(self, volume: ubi.Volume, size: int | None = None) -> str:
        if volume.name in cannoli.PREREQUISITES:
            pinned = cannoli.PREREQUISITES[volume.name][1]
            return pinned if self.firmware == "8349" else "0" * 64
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


# The OTA's images, already read out, matching the pins. The Echo holds 8349's
# bootloader.
@pytest.fixture
def parts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader]
) -> pathlib.Path:
    directory = tmp_path / "parts"
    directory.mkdir()
    for file in dict.fromkeys(cannoli.UPGRADE_PARTS.values()):
        data = (b"hsqs" if file == "system.img" else FIT) + file.encode()
        (directory / file).write_bytes(data)
    bootloader = b"NANDCFG!" + b"the 8349 bootloader"
    for index in range(4):
        image = directory / f"brhgptlk_{index}.img"
        image.write_bytes(bootloader)
        rig[0].holds[image.stem] = bootloader
    pins = {}
    for name, file in cannoli.UPGRADE_PARTS.items():
        if name not in cannoli.STOCK or name in pins:
            continue
        data = (directory / file).read_bytes()
        pins[name] = (len(data), hashlib.sha256(data).hexdigest())
    pins["brhgptlk"] = (len(bootloader), hashlib.sha256(bootloader).hexdigest())
    monkeypatch.setattr(cannoli, "PARTS", directory)
    monkeypatch.setattr(cannoli, "STOCK", pins)
    monkeypatch.setattr(
        cannoli, "PREREQUISITES", {name: pins[name] for name in cannoli.PREREQUISITES}
    )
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
    """Point a module's ARGUMENTS at one of Cannoli's targets."""
    assert isinstance(module.ARGUMENTS, argparse.Namespace)
    arguments = module.ARGUMENTS
    monkeypatch.setattr(
        name="target", target=arguments, value=TARGETS[declaration.CANNOLI][name]
    )
    monkeypatch.setattr(name="build", target=arguments, value="")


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


def layer(tmp_path: pathlib.Path, name: str) -> overlay.Overlay:
    """Give a layer named `name` with one file, read from a ZIP under `tmp_path`.

    Returns:
        The layer.

    """
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as zipped:
        zipped.writestr(
            "overlay.json",
            json.dumps({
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
        cannoli.verify_parts(cannoli.Parts(parts))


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


@pytest.mark.usefixtures("rig")
def test_extracted_reads_missing_images_out_of_the_ota(
    parts: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {file.name: file.read_bytes() for file in parts.iterdir()}
    (parts / "tee2.img").unlink()
    seen: list[tuple[str, ...]] = []

    def extract(*, wanted: tuple[str, ...], work: pathlib.Path, **_: object) -> None:
        seen.append(wanted)
        for name in wanted:
            (work / f"{name}.img").write_bytes(held[f"{name}.img"])

    monkeypatch.setattr(cannoli, "extract", extract)
    monkeypatch.setattr(cannoli.updates, "download", lambda **_: parts / "ota.bin")
    assert cannoli.extracted().image("tee2") == parts / "tee2.img"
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


@pytest.mark.usefixtures("rig", "parts")
def test_restore_puts_the_otas_stock_images_back_on_both_slots(
    monkeypatch: pytest.MonkeyPatch, rig: tuple[Echo, Loader]
) -> None:
    echo, loader = rig
    aimed(cannoli, monkeypatch, "stock")
    echo.holds.update({"boot_b": b"TWRP", "uboot_b": b"the rooted bootloader"})
    cannoli.stage_restore()
    assert cannoli.asked == [cannoli.STOCK_WRITE]
    # Slot A first: a run that stops while slot B is written leaves a Dot booting stock
    assert echo.written() == [
        "system_a",
        "boot_a",
        "uboot_a",
        "system_b",
        "boot_b",
        "uboot_b",
    ]
    parts = cannoli.PARTS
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
def test_restoring_stock_through_the_loader_asks_to_put_stock_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cannoli, "wait_recovery", lambda _recovery: None)
    aimed(cannoli, monkeypatch, "stock")
    cannoli.stage_loader()
    assert cannoli.asked == [cannoli.STOCK_WRITE]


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


def test_the_asks_tell_of_the_soldered_cable_not_a_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "title", lambda: "Echo Dot (5th Generation)")
    assert "USB loader" in route.unlock_ask(device=declaration.CANNOLI)
    assert "test pads" in route.unlock_ask(device=declaration.CANNOLI)
    assert "soldered cable" in route.usb_ask(device=declaration.CANNOLI)
    assert route.waiting_line(device=declaration.CANNOLI) == ""
    assert "fastboot mode" in route.unlock_ask(device=BISCUIT)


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
    assert declaration.CONFIG.adb_off_builds == {declaration.BUILD}


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_backs_up_repacks_writes_slot_a_and_selects_it(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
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
            "nand": cannoli.nand(),
            "overlays": (),
            "recovery": echo,
            "stock": cannoli.PARTS / "system.img",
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


@pytest.mark.usefixtures("rig", "parts")
def test_the_root_stage_refuses_a_unit_that_still_needs_the_upgrade() -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    with pytest.raises(FatalError, match="needs the 8349 upgrade first"):
        cannoli.stage_root()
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
            State.UNLOCKED_TWRP,
        }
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
def test_the_upgrade_writes_nine_volumes_in_order_then_only_the_bootloader_that_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    echo = cannoli.Recovery()
    echo.firmware = "2022"
    echo.holds.update(dict.fromkeys(cannoli.BRHGPTLK, b"the launch bootloader"))
    echo.holds["brhgptlk_1"] = (cannoli.PARTS / "brhgptlk_1.img").read_bytes()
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
