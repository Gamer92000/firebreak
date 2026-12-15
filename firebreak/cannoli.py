from __future__ import annotations

import concurrent.futures
import dataclasses
import os
import pathlib
import re
import subprocess
import sys
import threading
import time

from firebreak import cannoli_build, cannoli_repack, identify, overlay, updates
from firebreak.android.ota import extract
from firebreak.cache import CACHE, fetch, unpack
from firebreak.devices import BUILDS, LOADER_UNLOCKS, brownie, cheesecake
from firebreak.devices.cannoli import Backup, LoadRam, Repack, Upgrade
from firebreak.host import (
    access_error,
    adb_shell,
    adb_state,
    devices,
    fastboot_checked,
    in_fastboot,
    usb_serial,
)
from firebreak.mediatek import bl2
from firebreak.plugin import FastbootFlash, Nand, Reboot, Step, Unlock, Write
from firebreak.states import State
from firebreak.ubi import B_VOLUMES, FAILED, Recovery, Volume, digest, require
from firebreak.ui import (
    ARGUMENTS,
    PROGRESS,
    SESSION,
    FatalError,
    again,
    confirm,
    passed,
    say,
    this_command,
    warn,
)

ADB_FAILED = "Cannoli " + FAILED
BL2_ROUNDS = 4
BOOTLOADER = (
    "write the 8349 bootloader, four volumes, which a 2022 unit needs for its LED ring"
)
BRHGPTLK = ("brhgptlk_0", "brhgptlk_1", "brhgptlk_2", "brhgptlk_3")
EFUSE = (
    "upgrade nine Cannoli volumes to stock 8349, which is one-way: the first"
    " 8349 TEE boot burns the anti-rollback eFuse"
)
FIRST_WRITE = "install TWRP in slot B, then replace slot A with rooted Fire OS"
LIMITS = {
    "access": 0x200000,
    "boot_a": 0xD0B000,
    "boot_b": 0xD0B000,
    "select-a": 0x200000,
    "select-b": 0x200000,
    "system_a": 131088384,
    "ubivol": 1024 * 1024,
    "uboot_a": 0xFC000,
    "uboot_b": 0xFC000,
}
# TWRP is taken as on USB without its driver on this many lists in a row, no fewer:
# Windows lists a new device before its driver binds.
LISTED = 2
LISTENING = "listening: connect the Echo's power now"  # the progress line while it does
MADE = CACHE / "cannoli-made"
NO_PRELOADER = "No preloader appeared; power on after the listener starts"
PARTS = CACHE / "cannoli-parts"
# How long the wait for TWRP's adb lasts, in seconds.
RECOVERY_WAIT = 180
STALE: dict[str | None, bool] = {}
# What the pinned OTA holds, by volume: the size and SHA-256 of each 8349 image.
# The four brhgptlk partitions take one bootloader image, which starts with
# MediaTek's NANDCFG! header, not with Android's boot image magic.
STOCK = {
    "boot_a": (
        10072064,
        "548dd73848cfcc76cb921ec5d8c68438c95886f4fc7187da9fa5f4b7efb8b201",
    ),
    "brhgptlk": (
        249856,
        "86e7da8927151fd5fd93ca00e03eeee6fe487233a8f1336db0d2713c6f19b13f",
    ),
    "mcupm_a": (
        122880,
        "37857df6481383e0a2a69d1e4e27935cb64f5b1df17fa5f74b77ab647c8dcaed",
    ),
    "scp_a": (
        1028096,
        "e241c5c3faa563efd48dd6a2361d4a1b04ecf9faecf4fc73d6ba5d0f505d20ba",
    ),
    "system_a": (
        131088384,
        "7d43452f951d285bde53838f424d3bd8ee8ebdb7538d83a942ffb0c32bbb5c36",
    ),
    "tee1": (
        647168,
        "b3be918bb0e3dd74e5e7b436809bfd83b9667e9ce58c0081e29aa8d78e7199d6",
    ),
    "tee2": (
        647168,
        "b3be918bb0e3dd74e5e7b436809bfd83b9667e9ce58c0081e29aa8d78e7199d6",
    ),
    "uboot_a": (
        991232,
        "1cb2c2eecfb1a6c2c154b9bf67abb763beb64138600762136bfd175c6bf0daa6",
    ),
}
# The firmware a unit must carry already to boot the rooted system.
PREREQUISITES = {name: STOCK[name] for name in ("mcupm_a", "scp_a", "tee1", "tee2")}
STOCK_WRITE = "put stock Fire OS 8349 back on both slots, TWRP gone"
UPGRADE_ORDER = (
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
UPGRADE_PARTS = {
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
# Seconds between the wait's reads of what this computer lists on USB: a read may
# start PowerShell.
USB_CHECK = 10


# Carries this unlock's plan out, one step at a time, on the Echo in front of it.
@dataclasses.dataclass
class Carrying:
    made: Made
    parts: Parts
    recovery: Recovery
    stock: bool
    transport: Transport
    daemon: pathlib.Path | None = None
    image: pathlib.Path | None = None  # the system image built here, when one was
    checks: dict[str, bytes] | None = None  # its files, for recovery's kernel to read
    layers: tuple[overlay.Overlay, ...] = ()
    tools: pathlib.Path | None = None

    def load(self, step: LoadRam) -> None:
        self.transport.ram(self.made.image(step.image), step.product)
        if step.image == "access":
            limits, title = nand().limits, nand().product.title()
            for name in B_VOLUMES:
                size = self.transport.variable("partition-size:" + name)
                require(
                    bool(re.fullmatch(r"(?:0x)?[0-9a-fA-F]+", size))
                    and int(size, 16) == limits[name],
                    f"Unexpected {title} B partition size",
                )

    def perform(self, step: Step) -> None:
        if isinstance(step, LoadRam):
            self.load(step)
        elif isinstance(step, FastbootFlash):
            PROGRESS.begin(estimate=90, label=step.label)
            self.transport.fastboot(
                "flash", step.target, str(self.made.image(step.image))
            )
            PROGRESS.end()
            passed(message=step.target + " written over fastboot")
        elif isinstance(step, Write):
            self.write(image=step.image, label=step.label, target=step.target)
        elif isinstance(step, Reboot):
            PROGRESS.begin(estimate=5, label=step.label)
            self.transport.fastboot("reboot")
            PROGRESS.end()
        elif isinstance(step, Upgrade):
            upgrade(parts=self.parts, recovery=self.recovery)
        elif isinstance(step, Backup):
            back_up(self.recovery)
        elif isinstance(step, Repack):
            built, self.checks = repacked(
                daemon=self.daemon,
                overlays=self.layers,
                recovery=self.recovery,
                tools=self.tools,
            )
            self.image = self.made.directory / "system_a.img"
            self.image.parent.mkdir(exist_ok=True, parents=True)
            self.image.write_bytes(built)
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
        volumes = self.recovery.volumes()
        made = image == "system_a" and self.image is not None
        if made:
            source = self.image
        elif self.stock or image == "boot_a":
            source = self.parts.image(
                image[:-2]
            )  # the OTA's stock image of either slot
        else:
            source = self.made.image(image)
        self.recovery.write(
            volumes[target], source, squashfs=self.checks if made else None
        )
        PROGRESS.end()
        passed(message=label.capitalize() + ", read back and verified")


@dataclasses.dataclass(frozen=True)
class Made:
    """The images of this unlock that firebreak makes from what it downloaded."""

    directory: pathlib.Path

    def image(self, name: str) -> pathlib.Path:
        found = self.directory / (name + ".img")
        require(found.is_file(), "Firebreak did not make the " + name + " image")
        return found


@dataclasses.dataclass(frozen=True)
class Parts:
    """Images firebreak read out of the pinned OTA."""

    directory: pathlib.Path
    images: dict[str, str] = dataclasses.field(default_factory=lambda: UPGRADE_PARTS)

    def image(self, name: str) -> pathlib.Path:
        # A stock image, named by the volume it is written to or by its own file.
        file = self.images.get(name, name + ".img")
        found = self.directory / file
        require(found.is_file(), "The OTA gave no " + file)
        return found


class Transport:
    def __init__(self, recovery: Recovery) -> None:
        self.recovery = recovery
        self.target = ["-s", recovery.serial] if recovery.serial else []

    def fastboot(self, *arguments: str, timeout: int = 180) -> str:
        try:
            result = subprocess.run(
                ["fastboot", *self.target, *arguments],
                check=False,
                stderr=subprocess.STDOUT,
                stdout=subprocess.PIPE,
                timeout=timeout,
            )
        except (subprocess.SubprocessError, OSError) as error:
            raise FatalError(
                message=f"{nand().product.title()} fastboot failed; no further writes"
                " attempted"
            ) from error
        text = result.stdout.decode()
        lines = text.splitlines()
        if lines[-1:] == ["fastboot: error: Command failed"]:
            lines.pop()
        require(
            result.returncode == 0,
            f"{nand().product.title()} fastboot failed; no further writes attempted"
            + (": " + " ".join(lines[-1].split())[-500:] if lines else ""),
        )
        fastboot_checked(said=text)
        return text

    # Starts an image in the bootloader's USB loader, which keeps it in RAM. The loader
    # answers on USB for under a second after power is connected, so the listener has to
    # be running first: the Echo's power is cut, listening begins, and the power is
    # connected again. The loader names the Echo, and firebreak addresses it so after.
    # The progress line runs only while firebreak listens and uploads: asked under a
    # line that ticks, the prompt was overwritten before it was read, and the screen
    # showed a step ticking by while it waited for an Enter nothing showed (2026-12-01).
    def ram(self, image: pathlib.Path, product: str) -> None:
        data = image.read_bytes()
        expected = bl2.checksum(data)
        PROGRESS.end()
        say(
            text=f"To start {image.stem} in the bootloader's USB loader, the Echo's"
            " power is cut and connected again while firebreak listens. Keep the USB"
            " cable plugged in."
        )
        if sys.stdin.isatty():
            input("Disconnect the Echo's power, wait 5 s, then press Enter: ")
        else:
            say(text="Disconnect the Echo's power now; firebreak listens next.")
        PROGRESS.begin(estimate=30, label=LISTENING)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            for attempt in range(BL2_ROUNDS):
                ready = threading.Event()
                future = pool.submit(bl2.listen, ready=ready)
                require(ready.wait(5), "BL2 listener did not start")
                try:
                    with future.result(timeout=50) as port:
                        PROGRESS.note(message="The Echo's bootloader answered.")
                        bl2.upload(port, data, expected=expected)
                except bl2.PortDeniedError as error:
                    PROGRESS.end(failed=True)
                    raise FatalError(message=port_denied(port=str(error))) from None
                except FatalError as error:
                    if error.message != NO_PRELOADER or attempt == BL2_ROUNDS - 1:
                        PROGRESS.end(failed=True)
                        raise
                    PROGRESS.note(
                        message="The Echo's bootloader did not answer. Cut its power"
                        " and connect it again"
                    )
                else:
                    PROGRESS.end()
                    break
        require(
            self.variable("product") == product,
            "Unexpected RAM loader; stop before writing flash",
        )
        serial = self.variable("serialno")
        require(
            bool(re.fullmatch(r"[A-Za-z0-9_-]{4,64}", serial)),
            "RAM loader gave no USB serial",
        )
        if self.recovery.serial not in {None, serial}:
            say(
                text=f"The bootloader names this Echo {serial}; firebreak addresses"
                " it so from here."
            )
        self.recovery.serial = serial
        self.target = ["-s", serial]
        passed(message="RAM fastboot identity verified")

    def variable(self, name: str) -> str:
        text = self.fastboot("getvar", name, timeout=20)
        found = re.search(
            r"(?:^|\n)(?:\(bootloader\) )?" + re.escape(name) + r":\s*(\S+)", text
        )
        require(found is not None, "Fastboot variable response was incomplete")
        return found[1]


def adopt(recovery: Recovery) -> None:
    # Takes the one Echo answering adb in recovery, when the serial adb shows for it
    # is not the one the loader gave.
    found = [
        line.split()[0]
        for line in devices(arguments=["adb", "devices"]).splitlines()
        if line.split()[1:2] == ["recovery"]
    ]
    if len(found) == 1 and found[0] != recovery.serial:
        say(text=f"TWRP answers adb as {found[0]}; firebreak addresses it so")
        recovery.serial = found[0]
        recovery.adb = ["adb", "-s", found[0]]


def back_up(recovery: Recovery) -> None:
    PROGRESS.begin(estimate=180, label="backing up slot A, slot B and misc")
    directory = backup_root() / (nand().product + "-" + (recovery.serial or "unknown"))
    unlock = LOADER_UNLOCKS[ARGUMENTS.target.device]
    label = f"{unlock.name} {unlock.source.sha256[:12]}"
    recovery.backup(directory, recovery.volumes(), label)
    PROGRESS.end()
    say(text=f"Slot A, slot B and misc are backed up in {directory}")


def backup_root() -> pathlib.Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or pathlib.Path.home()
    else:
        base = (
            os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share"
        )
    return pathlib.Path(base) / "firebreak-backups"


# What to do about a TWRP this computer lists on USB and adb does not see. TWRP is
# 18d1:d001 on USB, and the README's Windows setup binds a driver to 0bb4:0c01 alone.
def blind() -> str:
    if sys.platform != "win32":
        return "Run `adb kill-server`, which starts adb again."
    return (
        "Windows has no driver adb can use for it. Where it has none at all, Device"
        " Manager has it under Other devices, not as an Amazon device. Give it the"
        " driver you gave the fastboot: Update driver, Browse my computer, Let me"
        " pick, then Android ADB Interface or Android Bootloader Interface."
    )


# Writes the 8349 bootloader's four raw partitions, and only where the Echo's differs
# from it. A launch unit's bootloader does not start the 8349 SCP, and its LED ring
# stays dark until it is written. Nothing here is one-way.
def bootloader(*, ask: bool, parts: Parts, recovery: Recovery) -> None:
    """Write the 8349 bootloader, and only where the Echo's differs from it.

    A launch unit's bootloader does not start the 8349 SCP, and its LED ring
    stays dark until it is written. Nothing here is one-way.
    """
    bootloader, title = nand().bootloader, nand().bootloader_ask
    differing = [
        name for name in bootloader if not recovery.raw_carries(name, parts.image(name))
    ]
    if not differing:
        return
    if ask:
        confirm(force=SESSION.no_wait, what=title)
    for name in bootloader:
        PROGRESS.begin(estimate=30, label=f"write the 8349 bootloader: {name}")
        if name not in differing:
            PROGRESS.end(skipped=True)
            continue
        recovery.write_raw(name, parts.image(name))
        PROGRESS.end()


def carries_8349(recovery: Recovery, volume: Volume) -> bool:
    size, checksum = nand().prerequisites[volume.name]
    return (
        not volume.updating
        and volume.used >= size
        and recovery.remote_digest(volume, size) == checksum
    )


# Read the stock images this route writes out of the pinned OTA, once.
def extracted() -> Parts:
    tables = nand()
    tables.parts.mkdir(exist_ok=True, parents=True)
    parts = Parts(tables.parts, tables.images)
    names = (*tables.images, *tables.bootloader)
    files = {name: tables.images.get(name, name + ".img") for name in names}
    if not all((tables.parts / file).is_file() for file in files.values()):
        build = ARGUMENTS.build or ARGUMENTS.target.installs.build
        update = updates.download(build=build, builds=BUILDS[ARGUMENTS.target.device])
        wanted = tuple(
            dict.fromkeys(file.removesuffix(".img") for file in tables.images.values())
        )
        extract(update=update, wanted=(*wanted, *tables.bootloader), work=tables.parts)
    verify_parts(parts)
    return parts


def fits(parts: Parts, volumes: dict[str, Volume]) -> None:
    for name in nand().images:
        require(
            parts.image(name).stat().st_size <= volumes[name].capacity,
            "OTA part exceeds its volume: " + name,
        )


def layers() -> tuple[overlay.Overlay, ...]:
    """Read the layers the run was given with --overlay, in the order given.

    Returns:
        Each layer as read; a FatalError ends the run over the first that cannot be
        read, or is not one firebreak can read.

    """
    return tuple(overlay.load(path) for path in getattr(ARGUMENTS, "overlays", ()))


def loaders_of(parts: Parts, size: int) -> dict[str, bytes]:
    return cannoli_build.loaders(
        parts.image("uboot").read_bytes(), nand=nand(), recovery=size
    )


# Make every image this unlock writes over fastboot or from the PC.
def made(unlock: Unlock) -> Made:
    tables = nand()
    parts = extracted()
    recovery = unpack(download=unlock.source)
    boot_b = cannoli_build.recovery(
        parts.image("boot").read_bytes(),
        (recovery / "ramdisk-recovery.img").read_bytes(),
        (recovery / "libminuitwrp.so").read_bytes(),
        nand=tables,
    )
    save({"boot_b": boot_b, **loaders_of(parts, len(boot_b))})
    return Made(tables.made)


# What the UBI route needs of the Echo in front of it: another NAND Echo's device module
# holds its own, and Cannoli's are this module's own tables, read as they stand.
def nand() -> Nand:
    device = getattr(ARGUMENTS.target, "device", None)
    if device is brownie.BROWNIE:
        return brownie.NAND
    if device is cheesecake.CHEESECAKE:
        return cheesecake.NAND
    return Nand(
        assets=cannoli_build.ASSETS,
        boot_limit=cannoli_build.BOOT_LIMIT,
        bootloader=BRHGPTLK,
        bootloader_ask=BOOTLOADER,
        efuse_ask=EFUSE,
        fstab=cannoli_repack.FSTAB,
        images=UPGRADE_PARTS,
        key=cannoli_build.KEY,
        limits=LIMITS,
        load=cannoli_build.LOAD,
        made=MADE,
        order=UPGRADE_ORDER,
        parts=PARTS,
        prerequisites=PREREQUISITES,
        product="cannoli",
        ramdisk_rc=cannoli_build.RAMDISK_RC,
        recovery_config=cannoli_build.RECOVERY,
        stock=STOCK,
        system_limit=cannoli_repack.SYSTEM_LIMIT,
    )


def port_denied(*, port: str) -> str:
    product = nand().product
    return access_error(
        advice=f"this user cannot open {port}, the Echo's bootloader, so nothing"
        f" was sent. contrib/73-{product}.rules gives it to plugdev and to a user"
        f" at the machine; docs/{product}.md installs it.\n\nThen run it again"
        " with the new group, which a new login also has:\n\n"
    )


def repacked(
    *,
    daemon: pathlib.Path | None,
    overlays: tuple[overlay.Overlay, ...],
    recovery: Recovery,
    tools: pathlib.Path | None,
) -> tuple[bytes, dict[str, bytes]]:
    require(
        daemon is not None and tools is not None, "This unlock repacks with no tools"
    )
    return cannoli_repack.repack(
        daemon=daemon / "adbd",
        nand=nand(),
        overlays=overlays,
        recovery=recovery,
        stock=Parts(nand().parts, nand().images).image("system"),
        tools=tools,
    )


# What the light ring shows for as long as TWRP runs. The recovery's device trees
# name boot-anim as the trigger of each LED. A recovery with a script for the ring, as
# Brownie's has, takes it over; Cannoli's has none, and the kernel's animation goes on
# turning.
def ring() -> str:
    if (nand().assets / "leds.sh").is_file():
        return "TWRP has no screen, and fills its ring in orange once its adb is ready."
    return (
        "Its ring keeps turning for as long as TWRP runs: that is the kernel's own"
        " boot animation, which nothing in this recovery turns off. It is what TWRP"
        " looks like on this Echo, and no sign of a boot loop."
    )


def save(images: dict[str, bytes]) -> None:
    made = nand().made
    made.mkdir(exist_ok=True, parents=True)
    for name, data in images.items():
        (made / (name + ".img")).write_bytes(data)


def stage_loader() -> None:
    """Start the Echo in its USB loader and write slot B, up to its reboot."""
    unlock = LOADER_UNLOCKS[ARGUMENTS.target.device]
    stock = ARGUMENTS.target.unlock is None
    confirm(force=SESSION.no_wait, what=STOCK_WRITE if stock else FIRST_WRITE)
    recovery = Recovery(usb_serial(), product=nand().product)
    carrying = Carrying(
        made=made(unlock=unlock),
        parts=Parts(nand().parts, nand().images),
        recovery=recovery,
        stock=stock,
        transport=Transport(recovery),
    )
    first = next(i for i, step in enumerate(unlock.plan) if isinstance(step, Reboot))
    resident = in_fastboot()
    for step in unlock.plan[: first + 1]:
        if isinstance(step, LoadRam) and resident:
            # A loader an earlier run started is still in the Echo's RAM.
            resident = False
            continue
        carrying.perform(step)
    wait_recovery(recovery)


def stage_restore() -> None:
    """Put stock Fire OS 8349 back on both slots from the OTA, TWRP gone; data stays.

    Slot A first, so that a run that stops while slot B is written leaves a Dot that
    boots stock; the bootloader's USB loader is the way back into either case.
    """
    loader = LOADER_UNLOCKS[ARGUMENTS.target.device]
    select = next(
        step
        for step in loader.plan
        if isinstance(step, LoadRam) and step.image == "select-a"
    )
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    require("system_b" in recovery.volumes(), "This Dot has no system_b volume")
    recovery.stage_helper(fetch(download=loader.files["ubivol"]))
    confirm(force=SESSION.no_wait, what=STOCK_WRITE)
    parts = extracted()
    bootloader(ask=True, parts=parts, recovery=recovery)
    save(loaders_of(parts, 0))
    Carrying(
        made=Made(nand().made),
        parts=parts,
        recovery=recovery,
        stock=True,
        transport=Transport(recovery),
    ).run((
        Write(image="system_a", label="write stock 8349 to slot A", target="system_a"),
        Write(image="boot_a", label="write slot A's stock boot image", target="boot_a"),
        Write(
            image="uboot_a",
            label="write slot A's stock bootloader",
            target="uboot_a",
        ),
        Write(image="system_b", label="write stock 8349 to slot B", target="system_b"),
        Write(image="boot_b", label="write slot B's stock boot image", target="boot_b"),
        Write(
            image="uboot_b",
            label="write slot B's stock bootloader",
            target="uboot_b",
        ),
        LoadRam(image="select-a", label="select slot A", product=select.product),
        Reboot(label="restart into stock Fire OS"),
    ))


def stage_root() -> None:
    """Carry out the plan from TWRP: back up, repack, write slot A, select it."""
    unlock = ARGUMENTS.target.unlock
    given = (
        layers()
    )  # read first: one that cannot be read stops before the Echo is touched
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    require(
        not stale(recovery),
        "This unit's firmware needs the 8349 upgrade first; firebreak does that"
        " before it roots",
    )
    volumes = recovery.volumes()
    protected = {name: recovery.remote_digest(volumes[name]) for name in B_VOLUMES}
    recovery.stage_helper(fetch(download=unlock.files["ubivol"]))
    adbd = unpack(download=unlock.files["adbd"])
    tools = unpack(download=unlock.files["tools"])
    parts = extracted()
    bootloader(ask=True, parts=parts, recovery=recovery)
    save(loaders_of(parts, 0))
    carrying = Carrying(
        daemon=adbd,
        layers=given,
        made=Made(nand().made),
        parts=parts,
        recovery=recovery,
        stock=False,
        tools=tools,
        transport=Transport(recovery),
    )
    begin = unlock.plan.index(Backup())
    tail = unlock.plan[begin:]
    last = max(i for i, step in enumerate(tail) if isinstance(step, LoadRam))
    carrying.run(tail[:last])
    current = recovery.volumes()
    for name, checksum in protected.items():
        require(
            recovery.remote_digest(current[name]) == checksum,
            "Recovery slot B changed; leave the Echo in recovery",
        )
    carrying.run(tail[last:])


def stage_upgrade() -> None:
    """Bring a unit on firmware before 8349 up to it, asking about the eFuse first."""
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    volumes = recovery.volumes()
    images = nand().images
    require(
        set(images) <= set(volumes),
        "8349 upgrade volumes are missing on this unit",
    )
    if not stale(recovery):
        return  # already on 8349: nothing here is one-way, and nothing is asked
    say(text="Reading the Echo's protected volumes")
    parts = extracted()
    fits(parts, volumes)
    recovery.unmounted({name: volumes[name] for name in images})
    confirm(force=SESSION.no_wait, what=nand().efuse_ask)
    loader = LOADER_UNLOCKS[ARGUMENTS.target.device]
    recovery.stage_helper(fetch(download=loader.files["ubivol"]))
    upgrade(parts=parts, recovery=recovery)
    STALE.pop(recovery.serial or usb_serial(), None)
    passed(message="Firmware upgraded to 8349; the eFuse burns on the first boot")


# Tell whether the protected volumes are still those of firmware before 8349.
def stale(recovery: Recovery) -> bool:
    serial = recovery.serial or usb_serial()
    if serial not in STALE:
        volumes = recovery.volumes()
        needed = nand().prerequisites
        STALE[serial] = not set(needed) <= set(volumes) or any(
            not carries_8349(recovery, volumes[name]) for name in needed
        )
    return STALE[serial]


# Tell what the Echo in front of firebreak is doing, in the route's states.
def state() -> State:
    if in_fastboot():
        return State.LOADER
    connected = adb_state()
    if "unauthorized" in connected:
        return State.STOCK_BOOTED
    if connected == "recovery":
        return twrp()
    if connected == "device":
        rooted = (
            adb_shell(command="getprop ro.product.device") == nand().product
            and adb_shell(command="id -u") == "0"
            and adb_shell(command="getprop ro.adb.secure") == "0"
        )
        if rooted:
            return State.UNLOCKED_BOOTED
        booted = adb_shell(command="getprop sys.boot_completed") == "1"
        return State.STOCK_BOOTED if booted else State.BOOTED
    return State.NONE


def twrp() -> State:
    recovery = Recovery(usb_serial(), product=nand().product)
    try:
        recovery.check()
    except FatalError:
        return State.STARTING
    return State.STALE_TWRP if stale(recovery) else State.UNLOCKED_TWRP


# What to say when TWRP has not answered: by what this computer last listed of the Echo
# on USB, and by what the last check said, which is adb's own failure when adb could
# not run on the Echo at all. Slot A is untouched where the route waits: only TWRP and
# its bootloader are written before it.
def unanswered(*, ids: frozenset[tuple[int, int]], last: str) -> str:
    product = nand().product
    title = product.title()
    twrp = f"{title}-TWRP"
    if identify.TWRP_ID in ids and last == f"{title} {FAILED}":
        return (
            f"TWRP is running in slot B and is on USB as {usb_id(identify.TWRP_ID)},"
            f" {twrp}, but adb does not see it. {blind()} Nothing is written"
            " while the Echo waits, so it is safe left as it is. "
            + again()
            + " It carries on from TWRP."
        )
    if identify.TWRP_ID in ids:
        seen = (
            f"sees TWRP on USB as {usb_id(identify.TWRP_ID)}, {twrp}, but adb does not"
            f" answer as the TWRP this route wrote: {last}"
        )
    elif ids:
        seen = (
            "sees the Echo on USB as "
            + " and ".join(map(usb_id, sorted(ids)))
            + ", and not as TWRP, so the recovery did not start"
        )
    else:
        seen = (
            "sees nothing from the Echo on USB, so the recovery did not start, or"
            " started without its USB: check the soldered wires and try another USB"
            " port"
        )
    return (
        f"TWRP did not answer within {RECOVERY_WAIT // 60} minutes, and this computer"
        f" {seen}. Nothing has been written to slot A. Keep slot B selected and run"
        f" {this_command()} again, which restarts into TWRP. If it fails the same way,"
        " docs/troubleshooting.md has more."
    )


def upgrade(*, parts: Parts, recovery: Recovery) -> None:
    """Write the nine 8349 volumes a 2022 unit needs, then the bootloader."""
    volumes = recovery.volumes()
    needed = nand().prerequisites
    for name in nand().order:
        PROGRESS.begin(estimate=120, label=f"write stock 8349 {name}")
        recovery.write(volumes[name], parts.image(name))
        PROGRESS.end()
    say(text="Re-reading the protected volumes")
    current = recovery.volumes()
    for name in needed:
        require(
            carries_8349(recovery, current[name]),
            "Prerequisite volume still differs: " + name,
        )
    bootloader(ask=False, parts=parts, recovery=recovery)


def usb_id(ids: tuple[int, int]) -> str:
    return f"{ids[0]:04x}:{ids[1]:04x}"


def verify_parts(parts: Parts) -> None:
    """Check the OTA's images against the 8349 ones this route was validated with."""
    stock, bootloader = nand().stock, nand().bootloader
    pins = {
        **stock,
        **{
            name: stock[name[:-2] + "_a"]
            for name in nand().images
            if name.endswith("_b") and name not in stock
        },
    }
    pins.update(dict.fromkeys(bootloader, stock.get("brhgptlk")))
    for name in (*nand().images, *bootloader):
        image = parts.image(name)
        require(
            (image.stat().st_size, digest(image)) == pins[name],
            "OTA part differs from the pinned 8349 image: " + image.name,
        )


def wait_recovery(recovery: Recovery) -> None:
    product = nand().product
    say(
        text=f"The {product.title()} is restarting into TWRP in slot B. {ring()}"
        f" TWRP is on USB as {usb_id(identify.TWRP_ID)}, {product.title()}-TWRP,"
        " which is not an Amazon device."
        + (
            " Windows can need a driver for it, as it did for the fastboot: where"
            " `adb devices` stays empty, this wait says so."
            if sys.platform == "win32"
            else ""
        )
    )
    checked, ids, last, listed, warned = float("-inf"), frozenset(), "", 0, False
    deadline = time.monotonic() + RECOVERY_WAIT
    while time.monotonic() < deadline:
        try:
            recovery.check()
        except FatalError as error:
            last = error.message
            if last == f"{product.title()} {FAILED}":
                adopt(recovery)
        else:
            return
        now = time.monotonic()
        if now - checked >= USB_CHECK:
            checked = now
            ids = frozenset(
                (usb.vendor_id, usb.product_id) for usb in identify.echo_devices()
            )
            listed = listed + 1 if identify.TWRP_ID in ids else 0
            if (
                listed == LISTED
                and last == f"{product.title()} {FAILED}"
                and not warned
            ):
                warned = True
                warn(
                    text=f"This computer sees the Echo as {usb_id(identify.TWRP_ID)},"
                    f" {product.title()}-TWRP, but adb does not: TWRP is running."
                    f" {blind()} This run goes on by itself once adb sees the Echo."
                )
        time.sleep(2)
    raise FatalError(message=unanswered(ids=ids, last=last))
