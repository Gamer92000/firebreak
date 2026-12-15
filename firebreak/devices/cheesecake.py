from __future__ import annotations

import pathlib

from firebreak.cache import CACHE, Download
from firebreak.devices.authors import GAMER92000
from firebreak.devices.cannoli import Backup, LoadRam, Repack, Upgrade
from firebreak.plugin import (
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

BCB = "cheesecake-bcb-1"
BUILD = "8349"
# The recovery tree's releases hold everything this route downloads but the OTA; the
# clock Echo's own tree has not published one, so this route borrows Cannoli's: its
# programs run on this hardware, and the ramdisk and recovery image are rebuilt here
# from this Echo's own boot image, as Cannoli's route does for itself.
RELEASE = "recovery-2026-11-30/"

SOLDERED_USB = (
    "This Echo has no button to hold: its bootloader's USB loader is reached over"
    " three test pads under the rubber foot, as Cannoli's are. Solder D+, D- and"
    " ground to a USB cable or a breakout first, as this Echo's guide shows, and"
    " connect that to this computer. A step that needs the loader asks for the"
    " Echo's power to be cut and connected again while firebreak listens for it."
)
CHEESECAKE = Device(
    features=frozenset({Feature.AB_SLOTS, Feature.UBI}),
    models=frozenset({"AEOCZ"}),
    name="cheesecake",
    product="cheesecake",
    short_gesture=SOLDERED_USB,
    title="Echo Dot with Clock (5th Generation)",
    twrp_models=frozenset({"Cheesecake-TWRP"}),
    unlock_keeps_misc=True,
)
TREE = "https://github.com/Gamer92000/twrp_device_amazon_cannoli/releases/download/"
ADBD = Download(
    directory="adbd-8c38b2eb",  # the archive's name: a new one unpacks anew
    name="adbd-8c38b2eb.zip",
    root="",
    sha256="d1cf42b109efde11722871b54c1aa459451e3f7af4ff95e8070a7aa0b90f2b13",
    size=423866,
    url=TREE + RELEASE + "adbd-8c38b2eb.zip",
)
RECOVERY = Download(
    directory="twrp-cannoli-3.7.0_9-0-2026-11-30",
    name="twrp-cannoli-3.7.0_9-0-2026-11-30.zip",
    root="",
    sha256="4131662335003d0e8baa578bb56167e59e4666ddf57095215d02f781529ad55f",
    size=11723898,
    url=TREE + RELEASE + "twrp-cannoli-3.7.0_9-0-2026-11-30.zip",
)
TOOLS = Download(
    directory="cannoli-tools-0ff82b74",
    name="cannoli-tools-0ff82b74.zip",
    root="",
    sha256="7a637662eea964da053e195a9487b95e9fe88405389df665222ee40700fec662",
    size=163912,
    url=TREE + RELEASE + "cannoli-tools-0ff82b74.zip",
)
UBIVOL = Download(
    name="ubivol.img",
    sha256="8b9aa06adf53a6d6eee3e76a91dbfcc14c4a5990186df1283d2f158341041eff",
    size=406036,
    url=TREE + RELEASE + "ubivol.img",
)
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
BRHGPTLK = ("brhgptlk_0", "brhgptlk_1", "brhgptlk_2", "brhgptlk_3")
# What the pinned OTA holds, by volume: the size and SHA-256 of each 8349 image.
# The four brhgptlk partitions take one bootloader image, which starts with
# MediaTek's NANDCFG! header, not with Android's boot image magic.
STOCK_HASHES = {
    "boot_a": (
        9945088,
        "f58b26e7625c2302f120ec6c0f00bc6823cc5a29392bd6ef3bf611122881b8fd",
    ),
    "brhgptlk": (
        245760,
        "8185fe001317a7504d7afcdbf5ddb12b236c6eaec50a0d7717bd66c0b6320af6",
    ),
    "mcupm_a": (
        122880,
        "5e64b982dcf3f9bcbcd85092d522866afb09271e8bf507afb18a396590852f46",
    ),
    "scp_a": (
        1028096,
        "963103885f72eb6e3938f2726adb12aa54e0a085273d78268ce5e977c812937c",
    ),
    "system_a": (
        131088384,
        "44388acf78e37e9cf0491e5713f037f3625074120033ce13ef9626a6b384f39f",
    ),
    "tee1": (
        647168,
        "bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5",
    ),
    "tee2": (
        647168,
        "bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5",
    ),
    "uboot_a": (
        995328,
        "7e73f554f44476c2dd429e40377e7bf913eacaf09eb71f887050e87655cc9fa7",
    ),
}
# Every cheesecake build from 6562 to 8888 ships these same four, so no cheesecake
# needs the one-way upgrade Cannoli's does, and nothing here is one-way.
PREREQUISITES = {
    name: STOCK_HASHES[name] for name in ("mcupm_a", "scp_a", "tee1", "tee2")
}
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
NAND = Nand(
    assets=pathlib.Path(__file__).resolve().parents[1] / "assets" / "cheesecake",
    boot_limit=0xD0B000,
    bootloader=BRHGPTLK,
    bootloader_ask=(
        "write the 8349 bootloader, four volumes; every cheesecake build ships the"
        " same one, so a run writes it only where this Echo's differs"
    ),
    efuse_ask="",
    fstab="fstab.mt8519",
    images=UPGRADE_PARTS,
    # The clock Echo's own key, read from its brhgptlk beside Cannoli's.
    key=(
        int(
            "af0b1ad3cddf6b1ba1cb5282280c9e0867c8445394ac5a5ae9976b8fcad107c4"
            "e89052ce29be4b80a7051123e9ecd175df87d83ae08ee79f8bc5410a89173c6a78"
            "500f118d67f280b1723e21057fae868176f87c46d02eb0750aa493abbaf9e6ace0"
            "3928fc443ddd9c8fee9b7c9368b6b70750f848151e8eabf569bcde3f7e78f5817f4"
            "11f693a89a5bb722cac0216fe3bf35299c48509145f4730292d2b381f2c561747da"
            "5984f19d2756f100dd26d2b01f4fa590f64c39a15df2c53ea5905bba35da51619"
            "0bc9aef66616d9b5ab28df349395d90cfcc0829da25d34ef7d3d4f5e24f8784696"
            "6a202d5e9e4ec01ea392abec22cd1195c548bc94e0811ccb035",
            16,
        ),
        65537,
    ),
    limits=LIMITS,
    load=b"ubi read 41000000 boot_b cb6000;",
    made=CACHE / "cheesecake-made",
    order=(),
    parts=CACHE / "cheesecake-parts",
    prerequisites=PREREQUISITES,
    product="cheesecake",
    ramdisk_rc="init.recovery.mt8519.rc",
    recipes={
        "access": "access",
        "select-a": "select-a",
        "select-b": "select-b",
        "uboot_a": "root-a",
        "uboot_b": "recovery-b",
    },
    recovery_config=b"cheesecake-pvt-recovery\0",
    stock=STOCK_HASHES,
    system_limit=131088384,
)

BL2_CHEESECAKE_V1_0_0 = Unlock(
    author=GAMER92000,
    device=CHEESECAKE,
    family="bl2",
    files={"adbd": ADBD, "tools": TOOLS, "ubivol": UBIVOL},
    plan=(
        LoadRam(image="access", product="cheesecake"),
        LoadRam(image="select-a", label="keep slot A selected", product=BCB),
        FastbootFlash(image="boot_b", label="write TWRP to slot B", target="boot_b"),
        FastbootFlash(
            image="uboot_b", label="write slot B's bootloader", target="uboot_b"
        ),
        LoadRam(image="select-b", label="select slot B", product=BCB),
        Reboot(label="restart into slot B's TWRP"),
        Upgrade(),
        Backup(),
        Repack(),
        Write(image="system_a", label="write the rooted system", target="system_a"),
        Write(image="boot_a", label="write slot A's stock boot image", target="boot_a"),
        Write(
            image="uboot_a", label="write slot A's rooted bootloader", target="uboot_a"
        ),
        LoadRam(image="select-a", label="select slot A", product=BCB),
        Reboot(label="restart into rooted Fire OS"),
    ),
    requires=frozenset({Feature.AB_SLOTS, Feature.UBI}),
    source=RECOVERY,
    version="1.0.0",
)
CONFIG = DeviceConfig(
    adb_off_builds=frozenset({BUILD}),
    builds={
        BUILD: cdn_ota(
            path="cheesecake/update-kindle-cheesecake-NS6575_user_8349_0013323246980.bin",
            sha256="5d500609b358f49cdaac6b8331a453f80922b398371d7fef86f61189258c5d5f",
        )
    },
    default_build=BUILD,
    default_target=FIREOS6,
    device=CHEESECAKE,
    loader_unlock=BL2_CHEESECAKE_V1_0_0,
    targets=(
        Target(
            device=CHEESECAKE,
            goal=State.STOCK_BOOTED,
            installs=FireOs6(build=None),
            name=STOCK,
            summary="Amazon's Fire OS 8349 put back on both slots, TWRP gone, keeping"
            " userdata; needs the soldered USB connection",
            unlock=None,
        ),
        Target(
            device=CHEESECAKE,
            goal=State.UNLOCKED_BOOTED,
            installs=FireOs6(build=BUILD),
            name=FIREOS6,
            summary="root adb on Fire OS 6 8349, keeping the Echo's setup, with TWRP in"
            " slot B; firebreak makes the rooted system image itself, as it does for"
            " Cannoli. Every cheesecake build ships the same bootloader and TEE, so"
            " nothing here is one-way",
            unlock=BL2_CHEESECAKE_V1_0_0,
        ),
    ),
)
