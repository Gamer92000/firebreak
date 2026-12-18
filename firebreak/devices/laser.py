from __future__ import annotations

import pathlib

from firebreak.cache import CACHE, Download
from firebreak.devices.authors import GAMER92000
from firebreak.devices.cannoli import Backup, LoadRam, Repack
from firebreak.plugin import (
    ROOT_RULES,
    Device,
    DeviceConfig,
    FastbootFlash,
    Feature,
    FireOs6,
    Nand,
    Reboot,
    Target,
    Unlock,
    Write,
)
from firebreak.states import State
from firebreak.targets import FIREOS6, STOCK
from firebreak.updates import cdn_ota

# The boot image of Fire OS 6 8349, as its partition takes it: the size and the SHA-256
# of it, read from the OTA's payload. Hashing slot A's boot image against it tells what
# the Echo holds.
BOOT = {
    "8349": (
        10469376,
        "771c93d070a19f33928842779f2dabcc42fa50159f5d0dd7fab7ba17b1a32830",
    ),
}
BUILD = "8349"
# The OTA of the one build the route roots: 8349. All six builds ftvdb lists ship one
# LK, one U-Boot and one TEE, and the others are not pinned here.
BUILDS = {
    "8349": cdn_ota(
        path="2026/10/27/abcf99ed-160d-486c-b6e5-daa706fdb83e/"
        "update-kindle-laser_mt8512-NS6575_user_8349_0013323246980.bin",
        sha256="a117deba405ba3d8c17f0a1b054e24274ebd14b703150536abc5b0f00f88218f",
    ),
}
LASER = Device(
    features=frozenset({Feature.AB_SLOTS}),
    models=frozenset({"AEOLS"}),
    name="laser",
    product="laser",
    title="Amazon Echo (4th Generation)",
    twrp_models=frozenset({"Laser-TWRP", "omni_laser"}),
    unlock_keeps_misc=True,
)
# What the access loader reports for each partition the route writes, which stops a run
# before anything is flashed where it differs: as the one Laser's reported them.
LIMITS = {
    "access": 0x200000,
    "boot_a": 0x1000000,
    "boot_b": 0x1000000,
    "system_a": 0x3E800000,
    "uboot_a": 0x100000,
    "uboot_b": 0x100000,
}
# The sha256 of the U-Boot payload inside the OTA's uboot.img, which each patch table
# under assets/laser names as the stock it was made for.
PAYLOAD = "356d6a46cf0c96bf60577f2da624bed80a1fd4eeddca77802ba10ccd1122cf3e"
RELEASE = "recovery-2026-12-18/"
# The system image of the OTA, as its partition takes it: the size and the SHA-256.
ROOTFS = {
    "8349": (
        1048576000,
        "6fe737d5b7334dc894b7da1e3784ae7377e65625c66e695ddf5c0b6a3b59e545",
    ),
}
# The loader images this route makes for Laser, each by its table under `assets/laser`:
# the one the preloader takes, and the stock loader with its verity gate off, which slot
# A boots the rooted system with. Both were made by the same patches in laser-os-builder
# and ran on one Laser, the second in `uboot_b`, on 2026-11-26. Laser's stock loader
# boots the recovery from the active slot's boot image, so no loader of this route is
# written to `uboot_b`.
TABLES = {"access": "access", "uboot_a": "verity"}
# What the route needs of the OTA, read from its payload with firebreak's own reader.
NAND = Nand(
    assets=pathlib.Path(__file__).resolve().parents[1] / "assets" / "laser",
    boot=BOOT,
    # Stock U-Boot reads 0x6000 blocks, 12 MiB, of a boot partition into memory, and the
    # FIT it finds there has to fit in that: the recovery's ramdisk has what the stock
    # kernel and device tree leave of it.
    boot_limit=0xC00000,
    bootloader=(),
    bootloader_ask="",
    efuse_ask="",
    ext4=True,
    fstab="fstab.mt8512",
    images={"boot_a": "boot.img", "system_a": "system.img", "uboot_a": "uboot.img"},
    key=(
        int(
            "cca0f6154d4432f7f05ff8accaf88b00d58f7fa71bb32128ae56d841042f035a"
            "c5697aa31387f111882f84f88174c4d50f541607b48027c33425931e2174df51"
            "262b17708800ad8855cabf3967cdc13e1b59056ffe0d9c7596a3ee8ade95cc56"
            "d981dc8d340d286424388ef99dc1dc1fef8324eac2bdb07c2fc4e3cd81ac307e"
            "18e9f602742f9d68a604eecab71f12f3f1ba314297d90464841e9b12f37611d7"
            "e38b024af49af979f442279f223afdccbc488b6f8b7d0f96e6f1e41316b2e053"
            "db7e27ea72d0abbcd1168ff0cfb44cc0d2f45e145efbaecb50e85e2e70bf2931"
            "0405e19c9c2cb2a3b6c38ce699b73dbcdafcbcf1637a13845fc13614501a65d7",
            16,
        ),
        65537,
    ),
    limits=LIMITS,
    load=b"",
    made=CACHE / "laser-made",
    # The stock fstab mounts the root with `verify`, which the rooted image's has no
    # hash tree for; the loader written to `uboot_a` takes the same gate off U-Boot's
    # own boot.
    mounts=(b"/ ext4 ro wait,recoveryonly,verify", b"/ ext4 ro wait,recoveryonly"),
    order=(),
    parts=CACHE / f"laser-parts-{BUILD}",
    prerequisites={},
    product="laser",
    # The tree's own init file starts the ring's script, which the tree builds into the
    # ramdisk, so the packer leaves both as they are.
    ramdisk_rc=None,
    recipes=TABLES,
    recovery_config=b"laser-mt8512-recovery\0",
    ring=True,
    rollback={},
    # Cannoli's rules, and a permissive shell domain for the root shell adbd spawns.
    rules=ROOT_RULES + b"permissive shell\n",
    stock={
        "boot_a": BOOT[BUILD],
        "system_a": ROOTFS[BUILD],
        "uboot_a": (
            753664,
            "8de1fafe0771559521175a621abd67ef89c59802f0eecfbddc92cf6834ea08f7",
        ),
    },
    system_limit=0x3E800000,
)


# All three come from Laser's own release, none from Cannoli's, Brownie's or
# Cheesecake's: the daemon and the policy tool hold their programs byte for byte, packed
# again by Laser's tree under names of its own. They are built and pinned here. One
# Laser ran on 2026-12-17 with the daemon and the tool and the tree's recovery of the
# day before, which had no script for the light ring, and a second run on it started
# the tree's build of 2026-12-17, which carries its own and whose fstab named
# partitions a Laser does not give. The recovery pinned is the tree's build of
# 2026-12-18, which names them, and it ran on that Laser on 2026-12-18, by this route
# from end to end, from a computer's cache. The release `recovery-2026-12-18` holds the
# three, and its files hash to their pins.
TREE = "https://github.com/Gamer92000/twrp_device_amazon_laser/releases/download/"
ADBD = Download(
    directory="laser-adbd-8c38b2eb",
    name="laser-adbd-8c38b2eb.zip",
    root="",
    sha256="0e379f7d007843bd02589cd4daa1a3f19882a7294ae505c8e0b77e64e9d6e799",
    size=423863,
    url=TREE + RELEASE + "laser-adbd-8c38b2eb.zip",
)
RECOVERY = Download(
    directory="twrp-laser-3.7.0_9-0-2026-12-18",
    name="twrp-laser-3.7.0_9-0-2026-12-18.zip",
    root="",
    sha256="1a2d73f3cbf32bb9312e418b60cad65edc7bf149a8782ea8d981ab7f1d9f19aa",
    size=8394223,
    url=TREE + RELEASE + "twrp-laser-3.7.0_9-0-2026-12-18.zip",
)
TOOLS = Download(
    directory="laser-tools-0ff82b74",
    name="laser-tools-0ff82b74.zip",
    root="",
    sha256="45cde125e6a34c1d6b28a6a919994bf0ce726c8e725f8b1ec9e62c45aa510904",
    size=163909,
    url=TREE + RELEASE + "laser-tools-0ff82b74.zip",
)

PRELOADER_V1_0_0 = Unlock(
    author=GAMER92000,
    device=LASER,
    family="preloader",
    files={"adbd": ADBD, "tools": TOOLS},
    plan=(
        LoadRam(image="access", product="laser"),
        FastbootFlash(image="boot_b", label="write TWRP to slot B", target="boot_b"),
        FastbootFlash(
            image="misc", label="select slot B and ask for its recovery", target="misc"
        ),
        Reboot(label="power-cycle the Echo into TWRP"),
        Backup(),
        Repack(),
        Write(image="system_a", label="write the rooted system", target="system_a"),
        Write(image="boot_a", label="write slot A's stock boot image", target="boot_a"),
        Write(
            image="uboot_a", label="write slot A's rooted bootloader", target="uboot_a"
        ),
        Write(image="misc", label="select slot A", target="misc"),
        Reboot(label="restart into rooted Fire OS"),
    ),
    requires=frozenset({Feature.AB_SLOTS}),
    source=RECOVERY,
    version="1.0.0",
)

CONFIG = DeviceConfig(
    adb_off_builds=frozenset(BUILDS),
    builds=BUILDS,
    default_build=BUILD,
    default_target=FIREOS6,
    device=LASER,
    loader_unlock=PRELOADER_V1_0_0,
    targets=(
        Target(
            device=LASER,
            goal=State.STOCK_BOOTED,
            installs=FireOs6(build=None),
            name=STOCK,
            summary=f"Amazon's Fire OS BUILD, {BUILD} when left out, put back on both"
            " slots, TWRP gone, keeping userdata, as Cannoli's route does; it starts"
            " in the Echo's preloader, so power-cycle the Echo when asked.",
            unlock=None,
        ),
        Target(
            device=LASER,
            goal=State.UNLOCKED_BOOTED,
            installs=FireOs6(build=BUILD),
            name=FIREOS6,
            summary="root adb on the Fire OS 6 an Echo holds, in place where firebreak"
            " lists it, keeping its setup; firebreak makes the rooted system image"
            " itself, with TWRP in slot B, as it does for Cannoli.",
            unlock=PRELOADER_V1_0_0,
        ),
    ),
)
