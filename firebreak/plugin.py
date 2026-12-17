from __future__ import annotations

import dataclasses
import enum
import hashlib
from typing import TYPE_CHECKING, Protocol

from firebreak.states import State

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from firebreak.cache import Download
    from firebreak.plan import Action

BOOT0 = "boot0"
ROOT_MOUNT = b"/ squashfs ro wait,slotselect"
ROOT_RULES = (
    b"permissive su\n"
    b"allow su * * *\n"
    b"allow init su process { transition siginh rlimitinh noatsecure }\n"
    b"allow su shell_exec file { read getattr map execute entrypoint open }\n"
    b"allow su system_file file { read getattr map execute entrypoint open }\n"
    b"allow adbd adbd process setcurrent\n"
    b"allow adbd su process { transition dyntransition }\n"
    b"allow su su process setcurrent\n"
    b"allow domain su fd use\n"
    b"allow wpa su unix_dgram_socket sendto\n"
)
STOCK_MOUNT = b"/ squashfs ro wait,verify,slotselect"


@dataclasses.dataclass(frozen=True)
class Author:
    home: str
    name: str
    short_name: str
    support: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class ClearBoot0Header:
    label: str = "clear the preloader header (boot0)"


@dataclasses.dataclass(frozen=True)
class Device:
    features: frozenset[Feature]
    name: str
    product: str
    title: str
    backup_rate: int = 11 << 19
    device_type_id: str = ""
    fastboot_command: bytes = b""
    fastboot_mode: str = ""
    full_restore: bool = True
    hardware_code: int | None = None
    hides_updater: bool = True
    layouts: tuple[Layout, ...] = ()
    models: frozenset[str] = frozenset()
    named_by_bootloader: bool = True
    recovery_command: bytes = b""
    short_gesture: str = ""
    thread: str = ""
    twrp_models: frozenset[str] = frozenset()
    unlock_keeps_misc: bool = False


@dataclasses.dataclass(frozen=True)
class DeviceConfig:
    device: Device
    adb_off_builds: frozenset[str] = frozenset()
    bootrom_unlock: Unlock | None = None
    builds: dict[str, Download] = dataclasses.field(default_factory=dict)
    default_build: str | None = None
    default_target: str | None = None
    fastbrick: Unlock | None = None
    fireos5_builds: frozenset[str] = frozenset()
    fireos5_chain: FireOs5Chain | None = None
    kamakiri_unlock: Unlock | None = None
    lk_values: frozenset[str] = frozenset()
    loader_unlock: Unlock | None = None
    targets: tuple[Target, ...] = ()


class DeviceStep(Protocol):
    """A step one unlock has: declared in its device's module and run by its code."""

    label: str


@dataclasses.dataclass(frozen=True)
class FastbootFlash:
    image: str
    target: str
    label: str = "flash over fastboot"


class Feature(enum.Enum):
    AB_SLOTS = "ab-slots"
    BOOT0 = "boot0"
    RPMB = "rpmb"
    SCREEN = "screen"
    UBI = "ubi"


@dataclasses.dataclass(frozen=True)
class FireOs5Chain:
    little_kernel: str
    recovery: Download
    twrp_version: str
    unlock: Unlock

    def booted(self, *, read: Callable[..., bytes]) -> State | None:
        data = read(size=self.recovery.size)
        if hashlib.sha256(data).hexdigest() != self.recovery.sha256:
            return None
        return State.AMONET_FIREOS5_BBOE_BOOTED

    def fastboot(self, *, little_kernel: str, unlocked: bool) -> State | None:
        if little_kernel != self.little_kernel:
            return None
        if unlocked:
            return State.AMONET_FIREOS5_FASTBOOT
        return State.STOCK_FIREOS5_FASTBOOT

    def twrp(self, *, little_kernel: str, version: str) -> State | None:
        if little_kernel != self.little_kernel:
            return None
        if version != self.twrp_version:
            return State.AMONET_FIREOS5_TWRP
        return State.AMONET_FIREOS5_BBOE_TWRP


@dataclasses.dataclass(frozen=True)
class FireOs5Magisk:
    package: Download


@dataclasses.dataclass(frozen=True)
class FireOs6:
    build: str | None


@dataclasses.dataclass(frozen=True)
class ForceFastboot:
    target: str
    label: str = "force fastboot"


class Layout(Protocol):
    def apply(self, *, raw: bytes) -> tuple[bytes, tuple[Action, ...]]: ...

    def describes(self, *, raw: bytes) -> bool: ...

    def revert(self, *, raw: bytes) -> tuple[bytes, tuple[Action, ...]]: ...


@dataclasses.dataclass(frozen=True)
class Nand:
    """What the UBI route needs of one NAND Echo, besides its device and unlock."""

    assets: pathlib.Path
    boot_limit: int
    bootloader: tuple[str, ...]
    bootloader_ask: str
    efuse_ask: str
    fstab: str
    images: dict[str, str]
    key: tuple[int, int]
    limits: dict[str, int]
    load: bytes
    made: pathlib.Path
    order: tuple[str, ...]
    parts: pathlib.Path
    prerequisites: dict[str, tuple[int, str]]
    product: str
    # The ramdisk's device init file, which the packer empties where the tree keeps
    # stock's writes in it. None where that file is the recovery's own, as Laser's is,
    # and stays as its tree built it.
    ramdisk_rc: str | None
    recovery_config: bytes
    stock: dict[str, tuple[int, str]]
    system_limit: int
    # The loader images this Echo's route makes, each by the patch table of its own
    # under `assets`. None is Cannoli's five, whose recovery loader is written to
    # uboot_b; Cheesecake's name those five, by their own tables; an Echo whose
    # route starts its recovery loader in the RAM, as Brownie's does, names four.
    recipes: dict[str, str] | None = None
    # The boot image of every surveyed stock build, by build number: the size and the
    # SHA-256 of each. Hashed against slot A's boot image, it tells what the Echo
    # holds. Empty where no builds were surveyed: every Echo then gets the unlock's
    # own build.
    boot: dict[str, tuple[int, str]] = dataclasses.field(default_factory=dict)
    # What the bootloader checks against the eFuse before it starts an image, by what
    # holds it: the volumes of each kind. Before firmware is written, the version each
    # of the Echo's images declares is read, and an image of a kind is refused whose is
    # lower. Empty where none was read: nothing is then compared.
    rollback: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)
    # A firmware that is in no OTA firebreak can read, as one unit carried it: the size
    # and the SHA-256 of each volume a unit is stale by. Where a stale Echo's carry all
    # of them, the upgrade says which firmware it takes the Echo to be on, and brings it
    # up as before. Empty where none was read: nothing is said.
    launch: dict[str, tuple[int, str]] = dataclasses.field(default_factory=dict)
    # The stock system image is SquashFS on a NAND Echo and ext4 on eMMC on Laser: the
    # rooted ext4 image is the stock one with its changes written back in place.
    ext4: bool = False
    # Whether the recovery's own ramdisk lights the light ring once its adb is ready,
    # as Laser's does, by a script its tree builds into it. firebreak packs no script
    # of its own for that Echo, and only says what the Echo will show.
    ring: bool = False
    # How the stock fstab mounts the root filesystem, and how the rooted system mounts
    # it: what the rooted image's fstab has in place of the stock line.
    mounts: tuple[bytes, bytes] = (STOCK_MOUNT, ROOT_MOUNT)
    # The SELinux statements magiskpolicy applies to the stock policy before a layer's.
    rules: bytes = ROOT_RULES


@dataclasses.dataclass(frozen=True)
class OneSlot:
    build: str
    package: Download


@dataclasses.dataclass(frozen=True)
class PayloadCommand:
    command: int
    label: str
    settle: float = 0.0


@dataclasses.dataclass(frozen=True)
class Reboot:
    into: str | None = None
    label: str = "reboot"


@dataclasses.dataclass(frozen=True)
class Repartition:
    label: str = "repartition"


@dataclasses.dataclass(frozen=True)
class ResetBcb:
    target: str
    label: str = "reset the bootloader control block"


@dataclasses.dataclass(frozen=True)
class Target:
    device: Device
    goal: enum.Enum
    installs: FireOs5Magisk | FireOs6 | OneSlot
    name: str
    summary: str
    unlock: Unlock | None


@dataclasses.dataclass(frozen=True)
class Unlock:
    device: Device
    family: str
    plan: tuple[Step, ...]
    requires: frozenset[Feature]
    source: Download
    version: str
    author: Author | None = None
    fastbricks: dict[str, str] = dataclasses.field(default_factory=dict)
    files: dict[str, Download] = dataclasses.field(default_factory=dict)
    layout: Layout | None = None
    little_kernel: str = ""
    payloads: dict[str, Download] = dataclasses.field(default_factory=dict)

    @property
    def name(self) -> str:
        return f"{self.family}-{self.device.name}-v{self.version}"

    def unmet(self) -> frozenset[Feature]:
        return self.requires - self.device.features


@dataclasses.dataclass(frozen=True)
class Write:
    image: str
    target: str
    label: str = "write"
    sector_offset: int = 0
    unrecoverable: bool = False


@dataclasses.dataclass(frozen=True)
class ZeroRpmb:
    expect: bytes
    label: str = "zero the RPMB"


type Step = (
    ClearBoot0Header
    | DeviceStep
    | FastbootFlash
    | ForceFastboot
    | PayloadCommand
    | Reboot
    | Repartition
    | ResetBcb
    | Write
    | ZeroRpmb
)
