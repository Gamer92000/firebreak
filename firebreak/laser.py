from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import hashlib
import os
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import TYPE_CHECKING

import serial
import serial.tools.list_ports

from firebreak import cannoli, fireos, overlay
from firebreak.cache import unpack
from firebreak.devices import LOADER_UNLOCKS
from firebreak.devices.cannoli import Backup, LoadRam, Repack
from firebreak.devices.laser import LIMITS
from firebreak.host import adb_shell, adb_state, fastboot_checked, stream, usb_serial
from firebreak.mediatek import bl2, fit
from firebreak.plugin import FastbootFlash, Reboot, Step, Write
from firebreak.states import State
from firebreak.ubi import MOUNT, Volume, digest, require
from firebreak.ubi import Recovery as Adb
from firebreak.ui import (
    ARGUMENTS,
    PROGRESS,
    SESSION,
    FatalError,
    clock,
    confirm,
    passed,
    say,
    warn,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    Trace = Callable[[str], None]

BACKUP = ("system_a", "boot_a", "uboot_a", "misc")
CUT = (
    "This computer's adb cuts what it sends at 0x1a, as a Windows adb that reads its"
    " stdin as text does, so each image goes to the Echo as a file, in pieces"
)
DOWNLOAD_LIMIT = 0x1E00000
FREE = 3
LOADER_WAY = (
    "Its TWRP is started through the preloader's USB window: firebreak asks you to"
    " disconnect the Echo's power and connect it again, with the USB cable left"
    " plugged in."
)
# The whole-image sha256 of the two loaders this route makes, which are the ones that
# ran on a Laser: the first on 2026-11-26, the second in `uboot_b` the same day.
LATER, MISSED, UPLOADED = "later", "missed", "uploaded"
LOADERS = {
    "access": "d7fe66dcc2718488a7adb8bb9b3b0bc6ed765bd7f90cdee3e55ac4964eb77646",
    "uboot_a": "48222d2cb19baafd613d1f632acdd8e3a72f070f6eb10ab58b5ca323f031acaa",
}
MIB = 1048576
MINIMUM_PIECE = 8 << 20
MISC_SIZE = 0x80000
NOT_THE_LOADER = (
    "An Echo is on USB in fastboot, but not under the access loader's name: it may"
    " be the stock fastboot, which this route never writes through. firebreak"
    " uploads the loader through the preloader's window instead"
)
NO_ROOM = (
    "TWRP has {free} MiB free under /tmp, where an image goes over in pieces of"
    " {least} MiB at least: nothing is written. Restart the Echo into TWRP and run"
    " again"
)
OPEN_GRACE = 0.9
PARTITIONS = {
    "boot_a": 0x1000000,
    "boot_b": 0x1000000,
    "recovery": 0x1000000,
    "system_a": 0x3E800000,
    "system_b": 0x3E800000,
    "uboot_a": 0x100000,
    "uboot_b": 0x100000,
}
PIECE = 64 << 20
POWER_ON = 0.25
PROBE = "/tmp/firebreak-probe"  # ruff: ignore[hardcoded-temp-file]
PROBE_BYTES = 1024
PROBE_SECONDS = 60
PRODUCT = "laser"
REBOOT_SECONDS = 60
REMOTE_PIECE = "/tmp/firebreak-piece"  # ruff: ignore[hardcoded-temp-file]
RESCUE_SECONDS = 600
ROOM = 2
SAID = {
    "boot_b": "TWRP is in slot B's boot image",
    "misc": "Slot B is selected, and its recovery asked for",
}
SERIAL = re.compile(pattern=r"[A-Za-z0-9_-]{4,64}")
SLOT_BLOCK = 0x368
SLOT_MAGIC = 0x42424100
STOCK_STREAM = "6bd574cae11bf258f12cd2bf2f463fd55732077daf2e45fae1fcc7a9a3e7f55c"
STREAM = "FIREBREAK-DD"
UNCARRIED = (
    "This computer's adb did not carry a 1 KiB probe to the Echo, so an image would"
    " not reach it whole: nothing is written. Check that `adb devices` lists the"
    " Echo as recovery, and run again"
)
WINDOW_SECONDS = 120
WRITABLE = frozenset({"boot_b", "misc"})
WRITE_SECONDS = 1800


@dataclasses.dataclass
class Carrying:
    made: cannoli.Made
    parts: cannoli.Parts
    recovery: Recovery
    restart: Callable[[], None]
    stock: bool
    transport: Transport
    daemon: pathlib.Path | None = None
    image: pathlib.Path | None = None  # the system image built here, when one was
    checks: dict[str, bytes] | None = None  # its files, for recovery's kernel to read
    key: bytes | None = None
    layers: tuple[overlay.Overlay, ...] = ()
    tools: pathlib.Path | None = None

    def perform(self, step: Step) -> None:
        if isinstance(step, LoadRam):
            data = self.made.image(step.image).read_bytes()
            sealed(data, step.image)
            self.transport.load(data)
        elif isinstance(step, FastbootFlash):
            PROGRESS.begin(estimate=90, label=step.label)
            data = (
                misc_image("b", recovery=True)
                if step.image == "misc"
                else self.made.image(step.image).read_bytes()
            )
            require(
                len(data) <= DOWNLOAD_LIMIT,
                "The RAM loader takes no more than its max-download-size, and the"
                f" {step.image} image is larger",
            )
            self.transport.flash(step.target, data)
            PROGRESS.end()
            passed(message=SAID[step.target])
        elif isinstance(step, Write):
            self.write(image=step.image, label=step.label, target=step.target)
        elif isinstance(step, Reboot):
            PROGRESS.begin(estimate=5, label=step.label)
            self.restart()
            PROGRESS.end()
        elif isinstance(step, Backup):
            cannoli.back_up(self.recovery)
        elif isinstance(step, Repack):
            require(
                self.daemon is not None and self.tools is not None,
                "This unlock repacks with no tools",
            )
            PROGRESS.begin(estimate=60, label="build the rooted system image")
            built, self.checks = cannoli.repacked(
                daemon=self.daemon,
                key=self.key,
                overlays=self.layers,
                parts=self.parts,
                recovery=self.recovery,
                tools=self.tools,
            )
            self.image = self.made.directory / "system_a.img"
            self.image.write_bytes(built)
            PROGRESS.end()
        else:
            raise FatalError(
                message="This unlock has a step firebreak cannot carry out: "
                + type(step).__name__
            )

    def run(self, steps: tuple[Step, ...]) -> None:
        for step in steps:
            self.perform(step)

    def write(self, *, image: str, label: str, target: str) -> None:
        PROGRESS.begin(estimate=180, label=label)
        volume = self.recovery.volumes()[target]
        made = image == "system_a" and self.image is not None
        with contextlib.ExitStack() as held:
            if target == "misc":
                source = held.enter_context(staged(misc_image("a")[: volume.capacity]))
            elif made:
                source = self.image
            elif self.stock or image == "boot_a":
                source = self.parts.image(image.removesuffix("_b"))
            else:
                source = self.made.image(image)
                sealed(source.read_bytes(), image)
            self.recovery.write(volume, source, files=self.checks if made else None)
        PROGRESS.end()
        passed(message=label[:1].upper() + label[1:] + ", read back and verified")


class Recovery(Adb):
    backed_up = BACKUP
    most = LIMITS["system_a"]

    def __init__(self, serial: str | None) -> None:
        super().__init__(serial, product=PRODUCT)

    def carries(self) -> None:
        if SESSION.carries is not None:
            return
        data = b"\x1a" * 16 + os.urandom(PROBE_BYTES - 16)
        try:
            with staged(data) as path:
                sent = stream(
                    arguments=[*self.adb, "shell", "cat > " + PROBE],
                    pieces=[path],
                    timeout=PROBE_SECONDS,
                )
            require(sent.returncode == 0, UNCARRIED)
            found = self.shell(f"wc -c < {PROBE}; sha256sum {PROBE}; rm -f {PROBE}")
        except subprocess.TimeoutExpired:
            raise FatalError(message=UNCARRIED) from None
        SESSION.carries = found.split()[:2] == [
            str(PROBE_BYTES),
            hashlib.sha256(data).hexdigest(),
        ]
        if not SESSION.carries:
            say(text=CUT)

    def pushed(self, volume: Volume, image: pathlib.Path) -> None:
        line = self.shell("df -Pk /tmp | tail -n 1").split()
        require(
            len(line) > FREE and line[FREE].isdigit(),
            "Recovery gave no free space under /tmp",
        )
        room = int(line[FREE]) * 1024 // ROOM // MIB * MIB
        require(
            room >= MINIMUM_PIECE,
            NO_ROOM.format(free=int(line[FREE]) // 1024, least=MINIMUM_PIECE // MIB),
        )
        piece = min(PIECE, room)
        at = 0
        with image.open("rb") as source:
            while block := source.read(piece):
                try:
                    with staged(block) as path:
                        self.push(path, REMOTE_PIECE)
                    self.shell(
                        f"dd if={REMOTE_PIECE} of={volume.node} bs={MIB}"
                        f" seek={at // MIB} conv=notrunc"
                    )
                except FatalError as error:
                    raise FatalError(
                        message=f"Writing {volume.name} failed in its piece at byte"
                        f" {at}; do not reboot: " + error.message
                    ) from error
                finally:
                    with contextlib.suppress(FatalError):
                        self.shell(f"rm -f {REMOTE_PIECE}")
                at += len(block)
        self.shell("sync")

    def readable(self, volume: Volume, files: dict[str, bytes]) -> None:
        self.shell(f"mkdir -p {MOUNT}; mount -o ro {volume.node} {MOUNT}")
        try:
            for path, data in files.items():
                found = self.command("exec-out", "cat " + f"{MOUNT}/{path}")
                require(found == data, "The Echo's kernel reads " + path + " otherwise")
        finally:
            self.shell(f"umount {MOUNT} 2>/dev/null || true; sync")

    def reboot(self) -> None:
        with contextlib.suppress(FatalError, subprocess.SubprocessError, OSError):
            self.command("reboot", timeout=30)

    def streamed(self, volume: Volume, image: pathlib.Path) -> None:
        said = stream(
            arguments=[
                *self.adb,
                "shell",
                f"dd of={volume.node} bs={MIB} 2>/dev/null; echo {STREAM}:$?; sync",
            ],
            pieces=[image],
            timeout=WRITE_SECONDS,
        ).stdout.strip()
        require(
            said.splitlines()[-1:] == [STREAM + ":0"],
            f"Writing {volume.name} failed; do not reboot:\n{said}",
        )

    def unmounted(self, volumes: dict[str, Volume]) -> None:
        sources = [
            line.split()[0] for line in self.shell("cat /proc/mounts").splitlines()
        ]
        for volume in volumes.values():
            require(
                volume.node not in sources
                and all(not source.endswith("/" + volume.name) for source in sources),
                "A target partition is mounted: " + volume.name,
            )

    def volumes(self) -> dict[str, Volume]:
        found = self.shell(
            "for link in /dev/block/platform/*/by-name/*"
            ' /dev/block/bootdevice/by-name/*; do [ -L "$link" ] || continue;'
            ' echo "${link##*/} $(readlink -f "$link")"; done'
        )
        nodes: dict[str, str] = {}
        for line in found.splitlines():
            name, _, node = line.partition(" ")
            require(
                bool(re.fullmatch(r"[a-z0-9_]+", name))
                and bool(re.fullmatch(r"/dev/block/mmcblk0p\d+", node)),
                "Recovery gave no eMMC partition for: " + line,
            )
            require(
                name not in nodes or nodes[name] == node,
                "Recovery names two partitions " + name,
            )
            nodes[name] = node
        volumes = {}
        for name, node in nodes.items():
            sectors = self.shell(f"cat /sys/class/block/{node.rpartition('/')[2]}/size")
            require(
                bool(re.fullmatch(r"[0-9]+", sectors)),
                "Recovery gave no size for " + name,
            )
            capacity = int(sectors) * 512
            volumes[name] = Volume(name, node, capacity, capacity, 0)
        for name, size in LIMITS.items():
            if name == "access":
                continue
            require(name in volumes, "Recovery names no " + name + " partition")
            require(
                volumes[name].capacity == size,
                f"Unexpected Laser partition size: {name}",
            )
        require(
            "misc" in volumes and SLOT_BLOCK <= volumes["misc"].capacity <= MISC_SIZE,
            "Recovery names no misc partition of a size stock gives it",
        )
        return volumes

    def write(
        self, volume: Volume, image: pathlib.Path, files: dict[str, bytes] | None = None
    ) -> None:
        """Write an image to an eMMC partition, and read it back.

        Over adb's stdin where this computer's adb carries it whole, otherwise as
        pieces pushed to the Echo's memory. The stock system image is too large for
        that memory to hold a copy, so it goes to the partition a piece at a time
        either way. With `files`, the partition is mounted read-only afterwards, and
        the Echo's kernel reads them back.
        """
        size = image.stat().st_size
        require(
            0 < size <= volume.capacity, "Image exceeds its partition: " + volume.name
        )
        self.carries()
        self.unmounted({volume.name: volume})
        if SESSION.carries:
            self.streamed(volume, image)
        else:
            self.pushed(volume, image)
        require(
            self.remote_digest(volume, size) == digest(image),
            "Readback mismatch: " + volume.name,
        )
        if files is not None:
            self.readable(volume, files)


class Transport:
    def __init__(self, serial: str | None) -> None:
        require(
            serial is None or bool(SERIAL.fullmatch(string=serial)),
            "Use the Echo's USB serial",
        )
        self.serial = serial
        self.target = ["-s", serial] if serial else []
        self.trace = traced if ARGUMENTS.verbose else None

    def await_loader(self) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.in_fastboot():
                return
            time.sleep(0.2)
        raise FatalError(
            message="The RAM loader's fastboot did not appear; nothing was written."
            " Power-cycle the Echo and run again"
        )

    def fastboot(self, *arguments: str, timeout: int = 900) -> str:
        try:
            result = subprocess.run(
                ["fastboot", *self.target, *arguments],
                check=True,
                stderr=subprocess.STDOUT,
                stdout=subprocess.PIPE,
                timeout=timeout,
            )
        except subprocess.CalledProcessError as error:
            output = error.stdout or b""
            raise FatalError(
                message="Laser fastboot failed; no further writes attempted:"
                " " + output.decode(errors="replace").strip()[-500:]
            ) from error
        except (subprocess.SubprocessError, OSError) as error:
            raise FatalError(
                message="Laser fastboot failed; no further writes attempted"
            ) from error
        text = result.stdout.decode()
        fastboot_checked(said=text)
        return text

    def flash(self, partition: str, image: bytes) -> None:
        require(partition in WRITABLE, "The Laser route never writes " + partition)
        with staged(image) as path:
            text = self.fastboot("flash", partition, str(path), timeout=1800)
        require("OKAY" in text, f"Fastboot did not confirm the write to {partition}")

    def identify(self) -> None:
        require(
            self.variable("product") == "laser",
            "Unexpected RAM loader; stop before writing flash",
        )
        serial = self.variable("serialno")
        require(bool(SERIAL.fullmatch(string=serial)), "RAM loader gave no USB serial")
        require(self.serial is None or serial == self.serial, "Fastboot serial differs")
        self.serial = serial
        self.target = ["-s", serial]
        for name, size in PARTITIONS.items():
            require(
                self.partition(name) == size, "Unexpected Laser partition size: " + name
            )
        limit = self.variable("max-download-size")
        require(
            bool(re.fullmatch(r"(?:0x)?[0-9a-fA-F]+", limit))
            and int(limit, 16) == DOWNLOAD_LIMIT,
            "The loader's max-download-size differs from the surveyed one",
        )
        passed(
            message="RAM loader verified; serial, product and partition geometry"
            " match the survey"
        )

    def in_fastboot(self) -> bool:
        words = (line.split()[:1] for line in fastboot_devices().splitlines())
        if self.serial is None:
            return any(
                bool(word) and bool(SERIAL.fullmatch(string=word[0])) for word in words
            )
        return any(word == [self.serial] for word in words)

    def listed_as_loader(self) -> bool:
        """Tell whether the access loader itself sits in fastboot.

        Returns:
            Whether fastboot lists a device under the name of the loader's USB
            interface, `Android Fastboot`, where the stock fastboot lists as
            `fastboot`.

        """
        lines = (line.split() for line in fastboot_devices().splitlines())
        return any(
            bool(SERIAL.fullmatch(string=words[0]))
            and words[1:] == ["Android", "Fastboot"]
            and (self.serial is None or words[0] == self.serial)
            for words in lines
            if words
        )

    def load(self, data: bytes) -> None:
        say(
            text="Loading the access loader into RAM through the preloader's USB window"
        )
        power_prompt()
        through_window(data, fresh=True, seconds=WINDOW_SECONDS, trace=self.trace)
        self.await_loader()
        self.identify()

    def partition(self, name: str) -> int:
        value = self.variable("partition-size:" + name)
        require(
            bool(re.fullmatch(r"(?:0x)?[0-9a-fA-F]+", value)),
            "Invalid fastboot partition size",
        )
        return int(value, 16)

    def reboot(self) -> None:
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            subprocess.run(
                ["fastboot", *self.target, "reboot"],
                check=False,
                stderr=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                timeout=REBOOT_SECONDS,
            )

    def rehearse(self, data: bytes) -> None:
        say(
            text="Practising the rescue move with nothing written: the loader's"
            " `reboot` hangs until the watchdog resets the Echo, about 30 s on,"
            " and the preloader window after that reset is caught"
        )
        stop = threading.Event()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            ready = threading.Event()
            waiting = pool.submit(
                through_window,
                data,
                fresh=False,
                ready=ready,
                seconds=RESCUE_SECONDS,
                stop=stop,
                trace=self.trace,
            )
            require(ready.wait(5), "The window catcher did not start")
            self.reboot()
            time.sleep(2)
            if not waiting.done() and self.in_fastboot():
                stop.set()
                raise FatalError(
                    message="After the loader's `reboot` the Echo is in fastboot"
                    " again and no preloader window was caught, so the rescue"
                    " move is not shown on this Echo; nothing was written."
                    " Power-cycle the Echo, which boots as before"
                )
            try:
                waiting.result(timeout=RESCUE_SECONDS + REBOOT_SECONDS)
            except FatalError as error:
                raise FatalError(
                    message="The preloader window after a reset was not caught, so"
                    " the rescue move is not shown on this Echo; nothing was"
                    " written. Power-cycle the Echo, which boots as before. "
                    + error.message
                ) from error
        self.await_loader()
        self.identify()
        passed(message="Rescue move shown: a window after a reset was caught")

    def variable(self, name: str) -> str:
        text = self.fastboot("getvar", name, timeout=20)
        found = re.search(
            r"(?:^|\n)(?:\(bootloader\) )?" + re.escape(name) + r":\s*(\S+)", text
        )
        require(found is not None, "Fastboot variable response was incomplete")
        return found[1]


def ask_power(*, then: str) -> None:
    require(
        sys.stdin.isatty(),
        "The power prompts need a terminal; run firebreak from an interactive shell",
    )
    running = PROGRESS.halt()
    if running:
        print()
    input("Disconnect the Echo's power, wait 5 s, then press Enter: ")
    print(then, flush=True)
    if running and PROGRESS.open:
        PROGRESS.start()


def cycle() -> None:
    ask_power(then="Connect the Echo's power now.")


def fastboot_devices() -> str:
    try:
        return subprocess.run(
            ["fastboot", "devices"],
            check=True,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            timeout=30,
        ).stdout
    except (subprocess.SubprocessError, OSError) as error:
        raise FatalError(
            message="fastboot did not answer; nothing was written"
        ) from error


def misc_image(active: str, *, recovery: bool = False) -> bytes:
    """Give the `misc` block that selects slot `active`, asking for its recovery or not.

    Stock U-Boot boots the recovery when the block's first bytes say `boot-recovery`,
    and clears that nowhere itself; the LK reads its slot decision from the block's
    end.

    Returns:
        The block, as large as fastboot takes the partition for.

    """
    require(active in {"a", "b"}, "Unknown slot")
    block = bytearray(MISC_SIZE)
    if recovery:
        block[:13] = b"boot-recovery"
    struct.pack_into("<I", block, 0x360, SLOT_MAGIC)
    block[0x364] = 1
    chosen, other = 0xBE, 0xBF
    block[0x365] = chosen if active == "b" else other
    block[0x366] = chosen if active == "a" else other
    return bytes(block)


def offer(data: bytes, device: str, *, first: float, fresh: bool, trace: Trace) -> str:
    try:
        port = serial.Serial(
            device,
            baudrate=921600,
            dsrdtr=False,
            rtscts=False,
            timeout=0.05,
            write_timeout=5,
            xonxoff=False,
        )
    except (serial.SerialException, OSError) as error:
        if time.monotonic() - first > OPEN_GRACE:
            warn(text=f"{device} stayed unopenable for {OPEN_GRACE} s: {error}")
            return MISSED
        return LATER
    with port:
        try:
            bl2.upload(port, data, trace=trace, window=True)
        except (FatalError, serial.SerialException, OSError) as error:
            said = getattr(error, "message", str(error))
            warn(
                text="That window did not take the loader ("
                + said
                + ("). Power-cycle the Echo to offer another" if fresh else ")")
            )
            return MISSED
    return UPLOADED


def power_prompt() -> None:
    ask_power(then="Listening now. Power the Echo on.")


def preloader() -> list[str]:
    found = [
        each.device
        for each in serial.tools.list_ports.comports()
        if (each.vid, each.pid) == bl2.USB_ID
    ]
    if sys.platform == "darwin":
        found = [each for each in found if each.startswith("/dev/cu.")]
    return sorted(found)


def rescue(*, check: bool, force: bool, select: str | None, serial: str | None) -> None:
    """Do what Laser's own `unlock` options ask, through the preloader's loader alone.

    `--check` practises the rescue move with nothing written. `--select-a` and
    `--select-b` write the block that selects a slot, and nothing else: the way back
    into an Echo whose other slot does not boot.
    """
    parts = cannoli.extracted()
    cannoli.save(cannoli.loaders_of(parts, 0))
    loader = cannoli.Made(cannoli.nand().made).image("access").read_bytes()
    sealed(loader, "access")
    transport = Transport(serial)
    transport.load(loader)
    if select is not None:
        if check:
            passed(message="Laser's RAM loader checked; nothing was written")
            return
        confirm(
            force=force,
            what=f"write the boot-control block that selects slot {select} again",
        )
        write(transport, "misc", misc_image(select))
        passed(message=f"Slot {select.upper()} is selected again. Power-cycle the Echo")
        return
    transport.rehearse(loader)
    passed(
        message="Laser's RAM loader and the rescue move checked; nothing was written"
    )
    say(text="The loader stays in fastboot until the Echo is power-cycled.")


def sealed(data: bytes, name: str) -> None:
    """Refuse a loader that is not the sealed image that ran on a Laser.

    Raises:
        FatalError: Naming what differs: the payload's hash, the signed stream, the
        signature, or the whole image.

    """
    try:
        image = fit.Fit(data)
        payload = image.prop(fit.IMAGE, "data")
        fresh = hashlib.sha256(payload).digest() == image.prop(
            fit.IMAGE + "/hash-1", "value"
        )
        stock = (
            hashlib.sha256(image.signed_stream(fit.SIGNATURE)).hexdigest()
            == STOCK_STREAM
        )
    except (ValueError, KeyError) as error:
        raise FatalError(
            message=f"Laser {name} image is not a loader FIT the preloader takes"
        ) from error
    require(
        fresh, f"Laser {name} image was edited after sealing: its data hash is stale"
    )
    require(
        stock,
        f"Laser {name} image differs from the stock loader outside its payload",
    )
    require(
        fit.verifies(image, cannoli.nand().key),
        f"Laser {name} image's signature does not verify under Amazon's key",
    )
    require(
        hashlib.sha256(data).hexdigest() == LOADERS[name],
        f"Laser {name} image is not the one validated on hardware",
    )


def stage_loader() -> None:
    """Start the Echo in the preloader's USB loader and write slot B.

    That goes up to the Echo's restart into TWRP.
    """
    unlock = LOADER_UNLOCKS[ARGUMENTS.target.device]
    stock = ARGUMENTS.target.unlock is None
    if stock:
        confirm(force=SESSION.no_wait, what=cannoli.stock_write(build=ARGUMENTS.build))
    elif not SESSION.upgrade_confirmed:
        confirm(force=SESSION.no_wait, what=cannoli.first_write())
    recovery = Recovery(usb_serial())
    transport = Transport(None)
    carrying = Carrying(
        made=cannoli.made(unlock=unlock),
        parts=cannoli.Parts(cannoli.nand().parts, cannoli.nand().images),
        recovery=recovery,
        restart=cycle,
        stock=stock,
        transport=transport,
    )
    first = next(i for i, step in enumerate(unlock.plan) if isinstance(step, Reboot))
    on_usb = transport.in_fastboot()
    resident = on_usb and transport.listed_as_loader()
    if on_usb and not resident:
        say(text=NOT_THE_LOADER)
    for step in unlock.plan[: first + 1]:
        if isinstance(step, LoadRam) and resident:
            resident = False
            transport.identify()
            continue
        carrying.perform(step)
    cannoli.wait_recovery(recovery)


def stage_restore() -> None:
    """Put the stock build back from its OTA, TWRP gone; data stays.

    Slot A first, then slot B, and last the block that selects slot A without the
    recovery's trigger: a run that stops before that block is written leaves the Echo
    coming back into its TWRP, where the next run goes on.
    """
    build = ARGUMENTS.build
    recovery = Recovery(usb_serial())
    recovery.check()
    recovery.carries()
    parts = cannoli.extracted(build=build)
    confirm(force=SESSION.no_wait, what=cannoli.stock_write(build=build))
    Carrying(
        made=cannoli.Made(cannoli.nand().made),
        parts=parts,
        recovery=recovery,
        restart=recovery.reboot,
        stock=True,
        transport=Transport(recovery.serial),
    ).run((
        Write(
            image="system_a", label=f"write stock {build} to slot A", target="system_a"
        ),
        Write(image="boot_a", label="write slot A's stock boot image", target="boot_a"),
        Write(
            image="uboot_a", label="write slot A's stock bootloader", target="uboot_a"
        ),
        Write(
            image="system_b", label=f"write stock {build} to slot B", target="system_b"
        ),
        Write(image="boot_b", label="write slot B's stock boot image", target="boot_b"),
        Write(
            image="uboot_b", label="write slot B's stock bootloader", target="uboot_b"
        ),
        Write(image="misc", label="select slot A", target="misc"),
        Reboot(label="restart into stock Fire OS"),
    ))


def stage_root() -> None:
    """Carry out the plan from TWRP: back up, repack, write slot A, select it."""
    unlock = ARGUMENTS.target.unlock
    given = cannoli.layers()
    key = fireos.lock_key()
    recovery = Recovery(usb_serial())
    recovery.check()
    recovery.carries()
    build = cannoli.rooted_build(recovery, given)
    parts = cannoli.extracted(build=build)
    cannoli.save(cannoli.loaders_of(parts, 0))
    Carrying(
        daemon=unpack(download=unlock.files["adbd"]),
        key=key,
        layers=given,
        made=cannoli.Made(cannoli.nand().made),
        parts=parts,
        recovery=recovery,
        restart=recovery.reboot,
        stock=False,
        tools=unpack(download=unlock.files["tools"]),
        transport=Transport(recovery.serial),
    ).run(unlock.plan[unlock.plan.index(Backup()) :])


@contextlib.contextmanager
def staged(data: bytes) -> Generator[pathlib.Path]:
    handle, name = tempfile.mkstemp(prefix="firebreak-laser-", suffix=".img")
    try:
        with os.fdopen(handle, "wb") as target:
            target.write(data)
        yield pathlib.Path(name)
    finally:
        pathlib.Path(name).unlink()


def state() -> State:
    if Transport(None).in_fastboot():
        return State.LOADER
    connected = adb_state()
    if "unauthorized" in connected:
        return State.STOCK_BOOTED
    if connected == "recovery":
        return twrp()
    if connected == "device":
        rooted = (
            adb_shell(command="getprop ro.product.device") == PRODUCT
            and adb_shell(command="id -u") == "0"
        )
        if rooted:
            return State.UNLOCKED_BOOTED
        booted = adb_shell(command="getprop sys.boot_completed") == "1"
        return State.STOCK_BOOTED if booted else State.BOOTED
    return State.NONE


def through_window(  # ruff: ignore[too-many-arguments]
    data: bytes,
    *,
    fresh: bool,
    ready: threading.Event | None = None,
    seconds: float,
    stop: threading.Event | None = None,
    trace: Trace = None,
) -> None:
    if ready is not None:
        ready.set()
    began = time.monotonic()
    deadline = began + seconds
    present = bool(preloader())
    if fresh:
        require(
            not present,
            "The Echo was already on when the listener started, so its window is"
            " nearly over; power-cycle it and run again",
        )
    live = not present
    tried: set[str] = set()
    appeared: dict[str, float] = {}
    while time.monotonic() < deadline and not (stop is not None and stop.is_set()):
        found = preloader()
        require(
            len(found) <= 1, "Multiple preloader ports; connect only the target Echo"
        )
        if not found:
            tried.clear()
            appeared.clear()
            live = True
        elif live:
            device = found[0]
            first = appeared.setdefault(device, time.monotonic())
            if fresh and first - began < POWER_ON:
                raise FatalError(
                    message="The Echo was powered on before the listener started, so"
                    " its window is nearly over; power-cycle it and run again"
                )
            if device not in tried:
                outcome = offer(data, device, first=first, fresh=fresh, trace=trace)
                if outcome == UPLOADED:
                    return
                if outcome == MISSED:
                    tried.add(device)
        time.sleep(0.02)
    raise FatalError(
        message=f"No preloader window was caught in {int(seconds)} s; nothing was"
        " written. Power-cycle the Echo and run again"
    )


def traced(line: str) -> None:
    print(f"  {clock()} {line}", flush=True)


def twrp() -> State:
    try:
        Recovery(usb_serial()).check()
    except FatalError:
        return State.STARTING
    return State.UNLOCKED_TWRP


def write(transport: Transport, partition: str, image: bytes) -> None:
    try:
        transport.flash(partition, image)
    except FatalError as error:
        raise FatalError(
            message=f"Writing {partition} failed; nothing after it was written. "
            + error.message
        ) from error
