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

from firebreak import cannoli_build, cannoli_repack, fireos, identify, overlay, updates
from firebreak.android.ota import extract
from firebreak.cache import CACHE, fetch, unpack
from firebreak.devices import (
    BUILDS,
    DEFAULT_BUILDS,
    LOADER_UNLOCKS,
    brownie,
    cheesecake,
    laser,
)
from firebreak.devices.cannoli import CANNOLI, Backup, LoadRam, Repack, Upgrade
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
from firebreak.mediatek.fit import Fit
from firebreak.plugin import (
    Device,
    FastbootFlash,
    Nand,
    Reboot,
    Step,
    Unlock,
    Write,
)
from firebreak.states import State
from firebreak.ubi import (
    B_VOLUMES,
    FAILED,
    Recovery,
    Volume,
    digest,
    load_backup,
    require,
)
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
# The boot image of every surveyed stock build, by build number: the size and the
# SHA-256 of each, as docs/devices.md read them. Hashing slot A's boot image against
# these tells what a Dot holds.
BOOT = {
    "4936": (
        10072064,
        "e85b6bb28b4e74ea588a035055d8b942f7d71ec9412e96deff12230106860b68",
    ),
    "6562": (
        10067968,
        "c61f2d43567c4a4c3bc89e31709e979a1323ff5a5b27d3adfef33cb05d73d5cc",
    ),
    "7577": (
        10067968,
        "f52fd77d51c9a8f1370cc8cf4640cfa8b5fbcca38cc8e8b1d6de1d0c264b5060",
    ),
    "8149": (
        10067968,
        "73954439cde22d2fb97b02869436d16822a7738e8fe78d32dd8d2a09b34a8a84",
    ),
    "8338": (
        10072064,
        "347e0b2efc8d581e4e556eb73336ba3e3d03739ac38cb39f384120439625ed3b",
    ),
    "8344": (
        10072064,
        "86ccfabd2077724e4bca2d07c4308d46c8ad457ab3899156e325f76c59f2c1a6",
    ),
    "8349": (
        10072064,
        "548dd73848cfcc76cb921ec5d8c68438c95886f4fc7187da9fa5f4b7efb8b201",
    ),
    "8888": (
        10072064,
        "6b1f8adeded3860454deb2a8d39bb4c8b2f1e8d01945985f4143816eb3976b2b",
    ),
}
BOOTLOADER = (
    "write the 8349 bootloader, four volumes, which a 2022 unit needs for its LED ring"
)
# Each of the four raw bootloader partitions, as large as the erase blocks it takes.
BOOTLOADER_BYTES = 0x40000
BRHGPTLK = ("brhgptlk_0", "brhgptlk_1", "brhgptlk_2", "brhgptlk_3")
EFUSE = (
    "upgrade nine Cannoli volumes to stock 8349, which is one-way: the first"
    " 8349 TEE boot burns the anti-rollback eFuse"
)
# What the firmware volumes hold in the OTA of each build that changes them, and so in
# every later build until the next of these: the size and the SHA-256 of each image. The
# four brhgptlk partitions take one bootloader image, which starts with MediaTek's
# NANDCFG! header, not with Android's boot image magic.
FIRMWARES = {
    "4936": {
        "brhgptlk": (
            245760,
            "74947829e4d9e3f4f219834054840844900a7780941fd2aa1a36cc97ea74520d",
        ),
        "mcupm_a": (
            122880,
            "37857df6481383e0a2a69d1e4e27935cb64f5b1df17fa5f74b77ab647c8dcaed",
        ),
        "scp_a": (
            1024000,
            "5bc3ac420dff0d1a4f77643a6e34710db0ce5b89d444e089e0b15893e114fa3d",
        ),
        "tee1": (
            634880,
            "fa265dce25b50661da6d2af86fbcfe33b27933ea45cba4632221b7d35cbd10e6",
        ),
        "tee2": (
            634880,
            "fa265dce25b50661da6d2af86fbcfe33b27933ea45cba4632221b7d35cbd10e6",
        ),
        "uboot_a": (
            991232,
            "4df373789f914788367ef3a5c363a096b0e39f0555f7fbca013e41dcf7822eff",
        ),
    },
    "6562": {
        "brhgptlk": (
            245760,
            "e54a5697225c2cb93ad81b7ce2c22e8e028ee74eb098bc3af65474a6f11665c0",
        ),
        "mcupm_a": (
            122880,
            "37857df6481383e0a2a69d1e4e27935cb64f5b1df17fa5f74b77ab647c8dcaed",
        ),
        "scp_a": (
            1028096,
            "e241c5c3faa563efd48dd6a2361d4a1b04ecf9faecf4fc73d6ba5d0f505d20ba",
        ),
        "tee1": (
            647168,
            "6cc5adc7c4afee908de2cfd5bfb4c0496aad264c5d85f8435ea5eaa56f937d39",
        ),
        "tee2": (
            647168,
            "6cc5adc7c4afee908de2cfd5bfb4c0496aad264c5d85f8435ea5eaa56f937d39",
        ),
        "uboot_a": (
            991232,
            "0f24ccc2569116c080477c86b647c8b3dfe3f7576a1db21a5ed15d53155d71ae",
        ),
    },
    "7577": {
        "brhgptlk": (
            249856,
            "c27a865f0520bca102027c2349ecab8edf8807dcd0d4db6419518aaccc9c9f35",
        ),
        "mcupm_a": (
            122880,
            "37857df6481383e0a2a69d1e4e27935cb64f5b1df17fa5f74b77ab647c8dcaed",
        ),
        "scp_a": (
            1028096,
            "e241c5c3faa563efd48dd6a2361d4a1b04ecf9faecf4fc73d6ba5d0f505d20ba",
        ),
        "tee1": (
            647168,
            "6cc5adc7c4afee908de2cfd5bfb4c0496aad264c5d85f8435ea5eaa56f937d39",
        ),
        "tee2": (
            647168,
            "6cc5adc7c4afee908de2cfd5bfb4c0496aad264c5d85f8435ea5eaa56f937d39",
        ),
        "uboot_a": (
            991232,
            "2f09953014ec0562e071552d5b439bf075cca6936a23995051682dc2bab0989e",
        ),
    },
    "8149": {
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
    },
}
# The firmware volumes the upgrade writes once slot A is stock: the co-processors, and
# the TEE pair last. `stock` writes them only where the Echo's differs from the build's.
FIRMWARE_VOLUMES = (
    "mcupm_a",
    "mcupm_b",
    "scp_a",
    "scp_b",
    "tee1",
    "tee2",
)
FIRST_WRITE = "install TWRP in slot B, then replace slot A with rooted Fire OS"
INCOMPLETE = (
    "Slot A's boot image is incomplete, as a run that stopped while it was written"
    " leaves it, so the build it held cannot be read: firebreak writes Fire OS 6"
    " {build} over it"
)
# A firmware older than every surveyed build, taken to be the 2022 launch firmware: the
# size and the SHA-256 of each volume a unit is stale by, as one factory unit carried
# them. It is in no OTA firebreak can read.
LAUNCH = {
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
LAUNCH_HELD = "This Echo carries the 2022 launch firmware, as read on one unit"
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
LOADER_WAY = (
    "Its TWRP is started through the bootloader's USB loader: firebreak asks for the"
    " Echo's power to be cut and connected again, with the USB cable left plugged in."
)
MADE = CACHE / "cannoli-made"
NO_BACKUP = (
    "Slot A's boot image is incomplete, as a run that stopped while it was written"
    " leaves it, and this computer holds no backup of the Echo from the unlock that"
    " was writing it: none can be made of a slot A left half-written, so nothing is"
    " written. TWRP is in slot B: docs/{guide} says how to put a stock build back on"
    " both slots"
)
NO_PRELOADER = "No preloader appeared; power on after the listener starts"
PARTS = CACHE / "cannoli-parts"
# What differs between two builds that ship one firmware: the images of the slots.
PER_BUILD = ("boot_a", "system_a")
# The firmware a unit must carry already to boot the rooted system.
PREREQUISITES = {
    name: FIRMWARES["8149"][name] for name in ("mcupm_a", "scp_a", "tee1", "tee2")
}
# How long the wait for TWRP's adb lasts, in seconds.
RECOVERY_WAIT = 180
# What the bootloader checks against the eFuse before it starts an image, by what holds
# it: the volumes of each kind on the Echo. The bootloader refuses an image whose
# version is below the eFuse's, and raises the eFuse's to any image's that is higher,
# so an image of a kind is written only where the Echo's declares no higher version.
# The bootloader's own version is held to the same rule.
ROLLBACK = {
    "MCUPM": ("mcupm_a", "mcupm_b"),
    "SCP": ("scp_a", "scp_b"),
    "TEE": ("tee1", "tee2"),
    "U-Boot": ("uboot_a", "uboot_b"),
}
# The system image of each pinned OTA, as its volume takes it: the size and the
# SHA-256 of each.
ROOTFS = {
    "4936": (
        131088384,
        "29d233edfe758213238dfa2ccd9ecdd5d4fa0109a405a2ebcc16bcb653a2bf00",
    ),
    "6562": (
        131088384,
        "d5de212a4bb9700349eba2f21690e293e58e29658b4e64b764fe632d1c25f731",
    ),
    "7577": (
        131088384,
        "eb623e3f9070e7f154fbb9aeddf31f24c86de7ea74cd28dc121f9058c20fd95d",
    ),
    "8149": (
        131088384,
        "2f469d98975bc03c84665202e18413ce3858efcbc22d1aeee8a5807ae2c43521",
    ),
    "8338": (
        131088384,
        "584fabac74242bd3ac1f28afc509860b9af053a18f21a192261f886acd64c5d7",
    ),
    "8344": (
        131088384,
        "33e94e02c2465fb414adc92e9e4a4aef2862b50468916459a49315d502456897",
    ),
    "8349": (
        131088384,
        "7d43452f951d285bde53838f424d3bd8ee8ebdb7538d83a942ffb0c32bbb5c36",
    ),
    "8888": (
        131088384,
        "5e2d8b891c36b9e8ebeedfa1d9847755820078c5b9e373e4c9eefb09303f68cb",
    ),
}
# The firmware each build's OTA ships, named by the build that first carried it: every
# build from 8149 on ships 8149's.
SHIPS = {
    "4936": "4936",
    "6562": "6562",
    "7577": "7577",
    "8149": "8149",
    "8338": "8149",
    "8344": "8149",
    "8349": "8149",
    "8888": "8149",
}
STALE: dict[str | None, bool] = {}
# What each pinned OTA holds, by volume: its firmware, its boot image and its system.
STOCK = {
    build: {
        **FIRMWARES[SHIPS[build]],
        "boot_a": BOOT[build],
        "system_a": ROOTFS[build],
    }
    for build in SHIPS
}
UNKNOWN_BUILD = (
    "Slot A holds a Fire OS build firebreak does not know, as the boot image in"
    " boot_a says: {read}. So nothing is written to it. TWRP is in slot B:"
    " docs/{guide} says how to put a stock build back on both slots"
)
# What a run asks before it writes a rooted build whose mark is off. The mark waits
# until `stock` has run on the Echo too, so the build may have run there already.
UNVERIFIED = (
    "rooted Fire OS 6 {} is not yet verified on hardware for the {}, so firebreak"
    " asks before it writes one"
)
UPGRADE_ORDER = ("system_a", "boot_a", "uboot_a", *FIRMWARE_VOLUMES)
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
# The bytes an `anti-rollback-version` property takes, where an image declares one.
VERSION_BYTES = 4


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
    key: bytes | None = None  # the adb key the rooted system lets in, or None for any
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
            PROGRESS.begin(estimate=60, label="build the rooted system image")
            built, self.checks = repacked(
                daemon=self.daemon,
                key=self.key,
                overlays=self.layers,
                parts=self.parts,
                recovery=self.recovery,
                tools=self.tools,
            )
            self.image = self.made.directory / "system_a.img"
            self.image.parent.mkdir(exist_ok=True, parents=True)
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
        volumes = self.recovery.volumes()
        made = image == "system_a" and self.image is not None
        if made:
            source = self.image
        elif self.stock or image == "boot_a":
            source = self.parts.image(
                image.removesuffix("_b")
            )  # the OTA's stock image of either slot
        else:
            source = self.made.image(image)
        self.recovery.write(
            volumes[target], source, squashfs=self.checks if made else None
        )
        PROGRESS.end()
        passed(message=label[:1].upper() + label[1:] + ", read back and verified")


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


def admitted(*, build: str, parts: Parts, recovery: Recovery) -> tuple[str, ...]:
    """Stop the run where the eFuse would refuse an image of `build`.

    The eFuse is raised only to the version of an image the bootloader has started, so
    `build` is refused whose image of a kind declares less than the Echo's own does.
    Nothing has been written when this stops a run.

    Returns:
        The kinds whose image of `build` declares more than the Echo's own, or where
        the Echo's declare none firebreak can read: the first boot of one may burn the
        eFuse up to it.

    """
    tables = nand(build=build)
    if not tables.rollback and not tables.bootloader:
        return ()
    theirs = declared(recovery)
    ours = {
        kind: fit_version(parts.image(names[0]).read_bytes())
        for kind, names in tables.rollback.items()
    }
    if tables.bootloader:
        ours["bootloader"] = loader_version(
            parts.image(tables.bootloader[0]).read_bytes()
        )
    for kind, mine in ours.items():
        require(
            mine is not None,
            f"The OTA's {kind} image declares no anti-rollback version",
        )
        theirs_here = theirs.get(kind, 0)
        require(
            theirs_here <= mine,
            f"Fire OS {build}'s {kind} declares anti-rollback version {mine}, below"
            f" the {theirs_here} this Echo's firmware already runs, so its eFuse"
            " would refuse it. Nothing was written",
        )
    return tuple(
        kind for kind, mine in ours.items() if kind not in theirs or theirs[kind] < mine
    )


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
    directory, label = backup_of(recovery)
    recovery.backup(directory, recovery.volumes(), label)
    PROGRESS.end()
    say(text=f"Slot A, slot B and misc are backed up in {directory}")


# Where this Echo's backup is kept, and the label of the unlock it is kept for.
def backup_of(recovery: Recovery) -> tuple[pathlib.Path, str]:
    directory = backup_root() / (nand().product + "-" + (recovery.serial or "unknown"))
    unlock = LOADER_UNLOCKS[ARGUMENTS.target.device]
    return directory, f"{unlock.name} {unlock.source.sha256[:12]}"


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


# Writes the build's four raw bootloader partitions, and only where the Echo's differs
# from it. A launch unit's bootloader does not start the 8349 SCP, and its LED ring
# stays dark until it is written.
def bootloader(
    *,
    ask: bool,
    build: str,
    parts: Parts,
    raising: tuple[str, ...] = (),
    recovery: Recovery,
) -> None:
    """Write `build`'s bootloader, and only where the Echo's differs from it.

    A launch unit's bootloader does not start the 8349 SCP, and its LED ring
    stays dark until it is written. The question says the write may be one-way where
    `raising` names the bootloader.
    """
    bootloader = nand().bootloader
    differing = [
        name for name in bootloader if not recovery.raw_carries(name, parts.image(name))
    ]
    if not differing:
        return
    if ask:
        confirm(
            force=SESSION.no_wait,
            what=bootloader_write(build=build, one_way="bootloader" in raising),
        )
    for name in bootloader:
        PROGRESS.begin(estimate=30, label=f"write the {build} bootloader: {name}")
        if name not in differing:
            PROGRESS.end(skipped=True)
            continue
        recovery.write_raw(name, parts.image(name))
        PROGRESS.end()


# What a run asks before it writes `build`'s bootloader: the table's own question for
# the device's default build, and where the write may raise the eFuse, saying so.
def bootloader_write(*, build: str, one_way: bool = False) -> str:
    asked = (
        nand().bootloader_ask
        if build == DEFAULT_BUILDS[ARGUMENTS.target.device]
        else f"write the {build} bootloader, four volumes"
    )
    if not one_way:
        return asked
    return (
        f"{asked}, which may be one-way: this Echo's bootloader declares a lower"
        " anti-rollback version than the build's, or none firebreak can read, and the"
        " build's burns the eFuse up to its own when it first starts"
    )


# Tell whether a volume holds an image of the size and the SHA-256 pinned.
def carries(*, pinned: tuple[int, str], recovery: Recovery, volume: Volume) -> bool:
    size, checksum = pinned
    return (
        not volume.updating
        and volume.used >= size
        and recovery.remote_digest(volume, size) == checksum
    )


# Tell whether a volume holds the default build's firmware image.
def carries_default(recovery: Recovery, volume: Volume) -> bool:
    return carries(
        pinned=nand().prerequisites[volume.name], recovery=recovery, volume=volume
    )


def declared(recovery: Recovery) -> dict[str, int]:
    """Read the anti-rollback versions the Echo's own firmware declares.

    Returns:
        By what holds them, the highest version the Echo's images of a kind declare,
        and the bootloader's. An image that is missing, that is no image firebreak can
        read, or that declares none holds no version.

    """
    tables, volumes, found = nand(), recovery.volumes(), {}
    for kind, names in tables.rollback.items():
        for name in names:
            volume = volumes.get(name)
            if volume is None or volume.updating or not volume.used:
                continue
            version = fit_version(recovery.head(volume, volume.used))
            if version is not None:
                found[kind] = max(found.get(kind, 0), version)
    for name in tables.bootloader:
        version = loader_version(recovery.raw_head(name, BOOTLOADER_BYTES))
        if version is not None:
            found["bootloader"] = max(found.get("bootloader", 0), version)
    return found


# Read the stock images this route writes out of the pinned OTA, once: the device's
# default build's, or those of `build`.
def extracted(*, build: str | None = None) -> Parts:
    chosen = build or DEFAULT_BUILDS[ARGUMENTS.target.device]
    tables = nand(build=chosen)
    tables.parts.mkdir(exist_ok=True, parents=True)
    parts = Parts(tables.parts, tables.images)
    names = (*tables.images, *tables.bootloader)
    files = {name: tables.images.get(name, name + ".img") for name in names}
    if not all((tables.parts / file).is_file() for file in files.values()):
        update = updates.download(build=chosen, builds=BUILDS[ARGUMENTS.target.device])
        wanted = tuple(
            dict.fromkeys(file.removesuffix(".img") for file in tables.images.values())
        )
        extract(update=update, wanted=(*wanted, *tables.bootloader), work=tables.parts)
    verify_parts(parts, chosen)
    return parts


# What `unlock` asks before its first write: with layers, naming the Fire OS build they
# are made for, which is the one the Echo comes out on.
def first_write() -> str:
    given = layers()
    if not given:
        return FIRST_WRITE
    return f"{FIRST_WRITE} {given[0].build}, the build a layer is made for"


def fit_version(data: bytes) -> int | None:
    """Read the anti-rollback version a FIT's configuration declares.

    Returns:
        The highest its configurations declare, or None where the bytes are no FIT
        firebreak can read or none of them declares one.

    """
    try:
        parsed = Fit(data)
    except ValueError:
        return None
    return max(
        (
            int.from_bytes(parsed.block[start : start + size], "big")
            for (_, name), (_, _, start, size) in parsed.props.items()
            if name == "anti-rollback-version" and size == VERSION_BYTES
        ),
        default=None,
    )


def fits(parts: Parts, volumes: dict[str, Volume]) -> None:
    for name in nand().images:
        require(
            parts.image(name).stat().st_size <= volumes[name].capacity,
            "OTA part exceeds its volume: " + name,
        )


# The surveyed build slot A holds, told by hashing its boot image: None where it is
# none of them, and in `read` each length hashed with what it read. The largest image
# size is read first, so that a longer image is never taken for a shorter one it
# begins with.
def installed_build(
    recovery: Recovery, read: list[tuple[int, str]] | None = None
) -> str | None:
    volume, surveyed = recovery.volumes()["boot_a"], nand().boot
    sizes = sorted({size for size, _ in surveyed.values()}, reverse=True)
    for size in sizes:
        if volume.used < size:
            continue
        checksum = recovery.remote_digest(volume, size)
        if read is not None:
            read.append((size, checksum))
        held = [build for build, image in surveyed.items() if image == (size, checksum)]
        if held:
            return held[0]
    return None


# Tell whether the Echo's protected volumes carry the launch firmware as the one unit
# read that firebreak has of it.
def launch_firmware(recovery: Recovery) -> bool:
    volumes = recovery.volumes()
    return bool(nand().launch) and all(
        carries(pinned=pinned, recovery=recovery, volume=volumes[name])
        for name, pinned in nand().launch.items()
    )


# The Fire OS build the layers are made for, which `unlock` puts on the Echo: each layer
# names one build, all of them the same, and one `unlock` roots where it stands.
def layer_build(*, device: Device, given: tuple[overlay.Overlay, ...]) -> str:
    build = given[0].build
    for layer in given:
        require(
            layer.build in BUILDS[device]
            and same_firmware(build=layer.build, device=device),
            f"{layer.name} {layer.version} is made for Fire OS 6 {layer.build}, a build"
            f" unlock puts on no {device.title}",
        )
    require(
        all(layer.build == build for layer in given),
        "the layers are made for more than one build: "
        + ", ".join(sorted({layer.build for layer in given})),
    )
    return build


def layers() -> tuple[overlay.Overlay, ...]:
    """Read the layers the run was given with --overlay, in the order given.

    Returns:
        Each layer as read, all made for one Fire OS build that `unlock` puts on the
        Echo; a FatalError ends the run over the first that cannot be read, is not one
        firebreak can read, or names another build.

    """
    given = tuple(overlay.load(path) for path in getattr(ARGUMENTS, "overlays", ()))
    if given:
        layer_build(device=ARGUMENTS.target.device, given=given)
    return given


def loader_version(data: bytes) -> int | None:
    r"""Read the anti-rollback version a bootloader declares in its own header.

    The version is in the GFH record of type 8, in bits 4 to 11 of its value. Each
    stock image keeps its header at 0x4000, and the search starts 0x300 before that.

    Returns:
        The version, or None where no such record is found.

    """
    for at in range(0x3D00, len(data) - 11, 4):
        if data[at : at + 4] == b"MMM\x01" and data[at + 6 : at + 8] == b"\x08\x00":
            return (int.from_bytes(data[at + 8 : at + 12], "little") >> 4) & 0xFF
    return None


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


# What the loader route needs of the Echo in front of it: another Echo's device module
# holds its own, and Cannoli's are this module's own tables, read as they stand. A run
# names its Echo by its target; the command names it before there is one.
def nand(*, build: str | None = None, device: Device | None = None) -> Nand:
    device = device or getattr(ARGUMENTS.target, "device", None)
    if device is brownie.BROWNIE:
        return brownie.nand(build=build or DEFAULT_BUILDS[device])
    if device is cheesecake.CHEESECAKE:
        return cheesecake.nand(build=build or DEFAULT_BUILDS[device])
    if device is laser.LASER:
        return laser.NAND
    chosen = build or DEFAULT_BUILDS[CANNOLI]
    return Nand(
        assets=cannoli_build.ASSETS,
        boot=BOOT,
        boot_limit=cannoli_build.BOOT_LIMIT,
        bootloader=BRHGPTLK,
        bootloader_ask=BOOTLOADER,
        efuse_ask=EFUSE,
        fstab=cannoli_repack.FSTAB,
        images=UPGRADE_PARTS,
        key=cannoli_build.KEY,
        launch=LAUNCH,
        limits=LIMITS,
        load=cannoli_build.LOAD,
        made=MADE,
        order=UPGRADE_ORDER,
        parts=PARTS.with_name(f"{PARTS.name}-{chosen}"),
        prerequisites=PREREQUISITES,
        product="cannoli",
        ramdisk_rc=cannoli_build.RAMDISK_RC,
        recovery_config=cannoli_build.RECOVERY,
        rollback=ROLLBACK,
        stock=STOCK[chosen],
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


def repacked(  # ruff: ignore[too-many-arguments]
    *,
    daemon: pathlib.Path | None,
    key: bytes | None,
    overlays: tuple[overlay.Overlay, ...],
    parts: Parts,
    recovery: Recovery,
    tools: pathlib.Path | None,
) -> tuple[bytes, dict[str, bytes]]:
    require(
        daemon is not None and tools is not None, "This unlock repacks with no tools"
    )
    return cannoli_repack.repack(
        daemon=daemon / "adbd",
        key=key,
        nand=nand(),
        overlays=overlays,
        recovery=recovery,
        stock=parts.image("system"),
        tools=tools,
    )


# Why a run that found this Echo in rooted Fire OS `build` roots it again: layers given,
# a listed build older than the unlock's, or an adb the image it runs leaves otherwise.
# Each is set in the system image slot A holds. None where the Echo is left as it is.
def rerooting(*, adb: str | None, build: str, way: str = LOADER_WAY) -> str | None:
    device, target = ARGUMENTS.target.device, ARGUMENTS.target.installs.build
    given = layers()
    listed = build in BUILDS[device] and same_firmware(build=build)
    if given:
        wanted = layer_build(device=device, given=given)
        why = (
            f"A layer goes into the image while slot A is written, so firebreak roots"
            f" Fire OS 6 {wanted} with the "
            + ("layers" if len(given) > 1 else "layer")
            + " given."
        )
    elif listed and fireos.outdated(build=build):
        confirm(
            force=SESSION.no_wait,
            what=f"This {device.title} runs rooted Fire OS 6 {build}. firebreak"
            f" roots Fire OS 6 {target} in its place: it installs TWRP in slot B"
            " again and replaces slot A's system. That keeps its setup and the rest"
            " of /data, but anything added to /system, layers included, has to be"
            " put on again",
        )
        SESSION.upgrade_confirmed = True
        why = f"firebreak roots Fire OS 6 {target} in its place."
    elif listed and adb is not None:
        why = (
            f"This run leaves its adb {adb}, which the image slot A holds sets, so"
            f" firebreak roots Fire OS 6 {build} again."
        )
    else:
        return None
    return f"This {device.title} runs rooted Fire OS 6 {build}. {why} {way}"


# Tell whether this computer holds a backup of the Echo that the unlock goes on from:
# one of a slot A mid-update cannot be made.
def resumable(recovery: Recovery) -> bool:
    directory, label = backup_of(recovery)
    if not (directory / "backup.json").is_file():
        return False
    try:
        load_backup(directory, recovery.serial, label, nand().product)
    except FatalError:
        return False
    return True


# What the light ring shows for as long as TWRP runs. The recovery's device trees
# name boot-anim as the trigger of each LED. A recovery with a script for the ring takes
# it over: Laser's, which its tree builds into its ramdisk, and Brownie's, for which a
# script under `assets` is packed in. Cannoli's has none, and the kernel's animation
# goes on turning. Cheesecake has a clock display where they have a ring, and the
# one Cheesecake that has run this recovery showed nothing on it, so only that is
# said of it.
def ring() -> str:
    table = nand()
    if table.ring or (table.assets / "leds.sh").is_file():
        return "TWRP has no screen, and fills its ring in orange once its adb is ready."
    if nand().product == "cheesecake":
        return (
            "TWRP has no screen, and nothing in this recovery drives the clock display:"
            " what it shows is the kernel's own doing, and no sign of a boot loop."
        )
    return (
        "Its ring keeps turning for as long as TWRP runs: that is the kernel's own"
        " boot animation, which nothing in this recovery turns off. It is what TWRP"
        " looks like on this Echo, and no sign of a boot loop."
    )


# The Fire OS `unlock` roots this Echo with: where layers are given, the one build they
# are made for, whichever the Echo holds; else the build slot A holds where firebreak
# lists it and it ships the firmware of the unlock's own build, and the unlock's over
# any other, as over a boot image a stopped run left incomplete, or over an older build
# the run was asked to replace. A build not yet rooted on this Echo is asked about
# first.
def rooted_build(recovery: Recovery, given: tuple[overlay.Overlay, ...] = ()) -> str:
    device, target = ARGUMENTS.target.device, ARGUMENTS.target.installs.build
    if not nand().boot:
        return target
    wanted = layer_build(device=device, given=given) if given else None
    volume = recovery.volumes()["boot_a"]
    if volume.updating or not volume.used:
        require(resumable(recovery), NO_BACKUP.format(guide=nand().product + ".md"))
        build = wanted or target
        say(text=INCOMPLETE.format(build=build))
    else:
        read: list[tuple[int, str]] = []
        held = installed_build(recovery, read=read)
        require(held is not None, unknown_build(read=tuple(read), used=volume.used))
        if wanted:
            if held != wanted:
                say(
                    text=f"This {device.title} runs Fire OS 6 {held}; a layer is made"
                    f" for {wanted}, which firebreak puts on it"
                )
            build = wanted
        elif (
            held in BUILDS[device]
            and same_firmware(build=held)
            and not (SESSION.upgrade_confirmed and fireos.outdated(build=held))
        ):
            build = held
            if fireos.outdated(build=held):
                say(
                    text=f"Slot A holds Fire OS 6 {held}, which firebreak roots where"
                    " it stands. Run the command again once the Echo is in rooted"
                    f" Fire OS to be asked about {target} in its place."
                )
        else:
            build = target
    if not BUILDS[device][build].verified:
        confirm(
            force=SESSION.no_wait,
            what=UNVERIFIED.format(build, device.title),
        )
    return build


# Tell whether `build`'s OTA ships the firmware the unlock's own build does: every image
# its table pins but its boot image and its system. The loaders are the unlock's build's
# U-Boot with its patches, so a build that ships that firmware is rooted where it
# stands, and any other is brought up to the unlock's.
def same_firmware(*, build: str, device: Device | None = None) -> bool:
    theirs, mine = nand(build=build, device=device).stock, nand(device=device).stock
    return {name: pin for name, pin in theirs.items() if name not in PER_BUILD} == {
        name: pin for name, pin in mine.items() if name not in PER_BUILD
    }


def save(images: dict[str, bytes]) -> None:
    made = nand().made
    made.mkdir(exist_ok=True, parents=True)
    for name, data in images.items():
        (made / (name + ".img")).write_bytes(data)


def stage_loader() -> None:
    """Start the Echo in its USB loader and write slot B, up to its reboot."""
    unlock = LOADER_UNLOCKS[ARGUMENTS.target.device]
    stock = ARGUMENTS.target.unlock is None
    if stock:
        confirm(force=SESSION.no_wait, what=stock_write(build=ARGUMENTS.build))
    elif not SESSION.upgrade_confirmed:
        confirm(force=SESSION.no_wait, what=first_write())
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
    """Put the stock build back from its OTA, TWRP gone; data stays.

    Both slots get its system, boot image and U-Boot, and the bootloader goes where
    the Echo's differs from the build's. The build's co-processor volumes and TEE go
    on only where the Echo's differ. Slot A first, so that a run that stops while slot
    B is written leaves a Dot that boots stock; the bootloader's USB loader is the way
    back into either case.
    """
    build = ARGUMENTS.build
    loader = LOADER_UNLOCKS[ARGUMENTS.target.device]
    select = next(
        step
        for step in loader.plan
        if isinstance(step, LoadRam) and step.image == "select-a"
    )
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    volumes = recovery.volumes()
    require("system_b" in volumes, "This Dot has no system_b volume")
    recovery.stage_helper(fetch(download=loader.files["ubivol"]))
    parts = extracted(build=build)
    raising = admitted(build=build, parts=parts, recovery=recovery)
    tables = nand(build=build)
    pins = tables.stock
    firmware = tuple(name for name in FIRMWARE_VOLUMES if name in tables.images)
    missing = sorted(set(firmware) - set(volumes))
    require(
        not missing,
        f"This Dot has no {' volume, no '.join(missing)} volume, where Fire OS"
        f" {build}'s firmware is written",
    )
    differing = tuple(
        name
        for name in firmware
        if not carries(
            pinned=pins[name] if name in pins else pins[name[:-2] + "_a"],
            recovery=recovery,
            volume=volumes[name],
        )
    )
    writes = {*differing, "uboot_a", "uboot_b"}
    written = {kind for kind, names in tables.rollback.items() if writes & set(names)}
    save(loaders_of(extracted(), 0))
    confirm(
        force=SESSION.no_wait,
        what=stock_write(
            build=build,
            firmware=differing,
            raising=tuple(kind for kind in raising if kind in written),
        ),
    )
    bootloader(ask=True, build=build, parts=parts, raising=raising, recovery=recovery)
    Carrying(
        made=Made(nand().made),
        parts=parts,
        recovery=recovery,
        stock=True,
        transport=Transport(recovery),
    ).run((
        Write(
            image="system_a", label=f"write stock {build} to slot A", target="system_a"
        ),
        Write(image="boot_a", label="write slot A's stock boot image", target="boot_a"),
        Write(
            image="uboot_a",
            label="write slot A's stock bootloader",
            target="uboot_a",
        ),
        *(
            Write(image=name, label=f"write stock {build} {name}", target=name)
            for name in differing
        ),
        Write(
            image="system_b", label=f"write stock {build} to slot B", target="system_b"
        ),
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
    key = fireos.lock_key()
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    require(
        not stale(recovery),
        "This unit's firmware needs the"
        f" {ARGUMENTS.target.installs.build} upgrade first; firebreak does that"
        " before it roots",
    )
    build = rooted_build(recovery, given)
    volumes = recovery.volumes()
    protected = {name: recovery.remote_digest(volumes[name]) for name in B_VOLUMES}
    recovery.stage_helper(fetch(download=unlock.files["ubivol"]))
    adbd = unpack(download=unlock.files["adbd"])
    tools = unpack(download=unlock.files["tools"])
    parts = extracted(build=build)
    raising = admitted(build=build, parts=parts, recovery=recovery)
    bootloader(ask=True, build=build, parts=parts, raising=raising, recovery=recovery)
    save(loaders_of(parts, 0))
    carrying = Carrying(
        daemon=adbd,
        key=key,
        layers=given,
        made=Made(nand().made),
        parts=parts,
        recovery=recovery,
        stock=False,
        tools=tools,
        transport=Transport(recovery),
    )
    tail = unlock.plan[unlock.plan.index(Backup()) :]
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
    """Bring a unit on older firmware up to the default build's, asking first."""
    build = DEFAULT_BUILDS[ARGUMENTS.target.device]
    recovery = Recovery(usb_serial(), product=nand().product)
    recovery.check()
    volumes = recovery.volumes()
    images = nand().images
    require(
        set(images) <= set(volumes),
        f"{build} upgrade volumes are missing on this unit",
    )
    if not stale(recovery):
        return  # already on the build's firmware: nothing here is one-way or asked
    say(text="Reading the Echo's protected volumes")
    parts = extracted()
    fits(parts, volumes)
    recovery.unmounted({name: volumes[name] for name in images})
    raising = admitted(build=build, parts=parts, recovery=recovery)
    if launch_firmware(recovery):
        say(text=LAUNCH_HELD)
    confirm(force=SESSION.no_wait, what=nand().efuse_ask)
    loader = LOADER_UNLOCKS[ARGUMENTS.target.device]
    recovery.stage_helper(fetch(download=loader.files["ubivol"]))
    upgrade(parts=parts, recovery=recovery)
    STALE.pop(recovery.serial or usb_serial(), None)
    passed(
        message=f"Firmware upgraded to {build}"
        + ("; the eFuse burns on the first boot" if raising else "")
    )


# Tell whether the protected volumes are still those of firmware before the default
# build's.
def stale(recovery: Recovery) -> bool:
    if not nand().prerequisites:
        return False
    serial = recovery.serial or usb_serial()
    if serial not in STALE:
        volumes = recovery.volumes()
        needed = nand().prerequisites
        STALE[serial] = not set(needed) <= set(volumes) or any(
            not carries_default(recovery, volumes[name]) for name in needed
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
        )
        if rooted:
            return State.UNLOCKED_BOOTED
        booted = adb_shell(command="getprop sys.boot_completed") == "1"
        return State.STOCK_BOOTED if booted else State.BOOTED
    return State.NONE


# What `stock` asks before it writes, naming the firmware volumes it will write and the
# kinds of image whose write may be one-way.
def stock_write(
    *, build: str, firmware: tuple[str, ...] = (), raising: tuple[str, ...] = ()
) -> str:
    extra = " with its TEE, SCP and MCUPM where they differ" if firmware else ""
    asked = f"put stock Fire OS {build} back on both slots{extra}, TWRP gone"
    if not raising:
        return asked
    return (
        f"{asked}, which may be one-way: this Echo's {', '.join(raising)}"
        f" {'declares' if len(raising) == 1 else 'declare'} a lower anti-rollback"
        " version than the build's, or none firebreak can read, and the first boot"
        " of the build's burns the eFuse up to it"
    )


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
            " started without its USB: check the"
            + (" USB cable" if product == "laser" else " soldered wires")
            + " and try another USB port"
        )
    return (
        f"TWRP did not answer within {RECOVERY_WAIT // 60} minutes, and this computer"
        f" {seen}. Nothing has been written to slot A. Keep slot B selected and run"
        f" {this_command()} again, which restarts into TWRP. If it fails the same way,"
        " docs/troubleshooting.md has more."
    )


# The refusal of a build no survey has read, with what was read of slot A's boot image
# to tell it by: each length hashed and its SHA-256 or, where the volume holds fewer
# bytes than the shortest image surveyed, how many it holds.
def unknown_build(*, read: tuple[tuple[int, str], ...], used: int) -> str:
    if read:
        found = "; ".join(
            f"over its first {size} bytes, sha256 {checksum}" for size, checksum in read
        )
    else:
        shortest = min(size for size, _ in nand().boot.values())
        found = (
            f"it holds {used} bytes, where the shortest boot image surveyed is"
            f" {shortest} bytes"
        )
    return UNKNOWN_BUILD.format(guide=nand().product + ".md", read=found)


def upgrade(*, parts: Parts, recovery: Recovery) -> None:
    """Write the build's images to the volumes of `order`, then the bootloader."""
    build = DEFAULT_BUILDS[ARGUMENTS.target.device]
    volumes = recovery.volumes()
    needed = nand().prerequisites
    for name in nand().order:
        PROGRESS.begin(estimate=120, label=f"write stock {build} {name}")
        recovery.write(volumes[name], parts.image(name))
        PROGRESS.end()
    say(text="Re-reading the protected volumes")
    current = recovery.volumes()
    for name in needed:
        require(
            carries_default(recovery, current[name]),
            "Prerequisite volume still differs: " + name,
        )
    bootloader(ask=False, build=build, parts=parts, recovery=recovery)


def usb_id(ids: tuple[int, int]) -> str:
    return f"{ids[0]:04x}:{ids[1]:04x}"


def verify_parts(parts: Parts, build: str) -> None:
    """Check the OTA's images against the pinned ones of the build they came from."""
    tables = nand(build=build)
    stock, bootloader = tables.stock, tables.bootloader
    pins = {
        **stock,
        **{
            name: stock[name[:-2] + "_a"]
            for name in tables.images
            if name.endswith("_b") and name not in stock
        },
    }
    pins.update(dict.fromkeys(bootloader, stock.get("brhgptlk")))
    for name in (*tables.images, *bootloader):
        image = parts.image(name)
        require(
            (image.stat().st_size, digest(image)) == pins[name],
            f"OTA part differs from the pinned {build} image: " + image.name,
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
