from __future__ import annotations

import dataclasses
import pathlib

from firebreak.cache import CACHE, Download
from firebreak.devices.authors import GAMER92000
from firebreak.devices.cannoli import SOLDERED_USB, Backup, LoadRam, Repack, Upgrade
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
# The boot image of every build ftvdb lists, by build number: the size and the
# SHA-256 of each, as docs/devices.md reads them. Hashing slot A's boot image
# against these tells what the Echo holds.
BOOT = {
    "6562": (
        9936896,
        "2dc03111f77712fb7a0a471e4fef6705c570b410982c4167382ab8a7aaf39049",
    ),
    "8149": (
        9940992,
        "13d2b9f071e77f70360d96de030e780c46606e908d08a66502215c1c82cb5e64",
    ),
    "8338": (
        9945088,
        "7ae7f574bd0e3bace417337789203514c583af74f8cf3d2cc2dd6e2c6e2ad46d",
    ),
    "8344": (
        9945088,
        "710deaacca3d956a2a58337971f282a95212443ca0896a82a811fc19d0188141",
    ),
    "8349": (
        9945088,
        "f58b26e7625c2302f120ec6c0f00bc6823cc5a29392bd6ef3bf611122881b8fd",
    ),
    "8888": (
        9940992,
        "10c7ecc41d6bbfab97417253a309b8ae69117df6104a6a45425532dfe2bbcfca",
    ),
}
# What `stock` and the unlock ask before they write the bootloader where the Echo's
# differs from the build's.
BOOTLOADER = "write the 8888 bootloader, four volumes"
# The four raw MTD partitions that take one bootloader image, as Cannoli's do.
BRHGPTLK = ("brhgptlk_0", "brhgptlk_1", "brhgptlk_2", "brhgptlk_3")
BUILD = "8888"
# No build is marked verified, though the unlock rooted 8349 on one Cheesecake on
# 2026-12-16: the mark also silences the question before `stock` writes a build, and
# `stock` has run on none.
BUILDS = {
    "6562": cdn_ota(
        path="2026/5/22/33dae131-13c0-41f2-a33b-68fe2d678ef1/"
        "update-kindle-cheesecake-NS6573_user_6562_0012853027460.bin",
        sha256="fcf0d25e7cfb1247a1e2eb1d7314dcdfa1c1445acc8d4db629de342342fcb780",
    ),
    "8149": cdn_ota(
        path="2026/9/29/fd811675-6a9f-4548-9d46-885d159d0c9b/"
        "update-kindle-cheesecake-NS65741_user_8149_0013222532484.bin",
        sha256="26be0733f2183b1388763f7b329f67394f6adf93e3c4952d04b03095c6bc77de",
    ),
    "8338": cdn_ota(
        path="2026/10/14/4d99ac0f-86b1-4d37-9254-a9e54fa5ca76/"
        "update-kindle-cheesecake-NS6575_user_8338_0013323244164.bin",
        sha256="65b6826a278728c5c6dedb5e29cc780b0a8bc7fb203fd15b05018a3e436b44fe",
    ),
    "8344": cdn_ota(
        path="2026/10/21/d9c028cd-3412-4f2e-9c6d-97b891f78f4c/"
        "update-kindle-cheesecake-NS6575_user_8344_0013323245700.bin",
        sha256="37e6b33e99b639310b36b6fd0697ebf2093c49a86f6c3558bffcc92478691dbe",
    ),
    "8349": cdn_ota(
        path="2026/10/27/3533971c-4d83-4c82-ab91-3e0dc31ad7ad/"
        "update-kindle-cheesecake-NS6575_user_8349_0013323246980.bin",
        sha256="5d500609b358f49cdaac6b8331a453f80922b398371d7fef86f61189258c5d5f",
    ),
    "8888": cdn_ota(
        path="2026/11/25/fc9f017d-f6c9-4bb7-afc4-72b33d68d48a/"
        "update-kindle-cheesecake-NS65751_user_8888_0013759592580.bin",
        sha256="5f6b55675734d9541ba745a528192e69b0a2ad88a3dd0f943d1768d85630e0f0",
    ),
}
CHEESECAKE = Device(
    features=frozenset({Feature.AB_SLOTS, Feature.UBI}),
    models=frozenset({"AEOCZ"}),
    name="cheesecake",
    product="cheesecake",
    short_gesture=SOLDERED_USB,
    title="Echo Dot with Clock (5th Generation)",
    twrp_models=frozenset({"Cheesecake-TWRP", "omni_cheesecake"}),
    unlock_keeps_misc=True,
)
# What `unlock` and `stock` ask before they upgrade firmware no listed build ships.
EFUSE = (
    "upgrade nine Cheesecake volumes to stock 8888, which may be one-way: the first"
    " 8888 TEE boot burns the anti-rollback eFuse where this Echo's TEE declares a"
    " lower anti-rollback version"
)
# What the firmware volumes hold in the OTA of every build, which all six ship alike:
# the size and the SHA-256 of each image, read from 8888's payload with firebreak's own
# reader on 2026-12-18 and equal to the survey in cheesecake-partitions.csv.
FIRMWARE = {
    "mcupm_a": (
        122880,
        "5e64b982dcf3f9bcbcd85092d522866afb09271e8bf507afb18a396590852f46",
    ),
    "scp_a": (
        1028096,
        "963103885f72eb6e3938f2726adb12aa54e0a085273d78268ce5e977c812937c",
    ),
    "tee1": (
        647168,
        "bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5",
    ),
    "tee2": (
        647168,
        "bbf5c171464eed2f8ed2639f4c562a3c6bf9151a70bf4cc83240baddb7e114a5",
    ),
}
# The images the route reads out of the OTA, by the volume each is written to: the
# slots' own, and the firmware that both slots take alike.
IMAGES = {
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
# What the access loader will report for slot B, which stops a run before anything is
# flashed where it differs: Cannoli's, which the one Cheesecake that has run the
# unlock reported, on 2026-12-16.
LIMITS = {"boot_b": 0xD0B000, "uboot_b": 0xFC000}
# The volumes the upgrade writes once slot A is stock: the co-processors, and the TEE
# pair last.
ORDER = (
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
# The sha256 of the U-Boot payload inside every OTA's uboot.img, which each patch table
# under assets/cheesecake names as the stock it was made for.
PAYLOAD = "ea6cec642de027f0b6e6fce7d5c609825ddedfb2aa00426194c930f35d327bb6"
RELEASE = "recovery-2026-12-14/"
# What the bootloader checks against the eFuse before it starts an image, by what holds
# it: the volumes of each kind on the Echo. It refuses an image whose version is below
# the eFuse's, and raises the eFuse's to any image's that is higher, so an image of a
# kind is written only where the Echo's declares no higher version. Cheesecake's
# bootloader carries Cannoli's checks, for all four kinds and for its own version.
ROLLBACK = {
    "MCUPM": ("mcupm_a", "mcupm_b"),
    "SCP": ("scp_a", "scp_b"),
    "TEE": ("tee1", "tee2"),
    "U-Boot": ("uboot_a", "uboot_b"),
}
# The system image of each build's OTA, as its volume takes it: the size and the SHA-256
# of each.
ROOTFS = {
    "6562": (
        131088384,
        "5f3be81036ccbd391a22daf452bb82c6ee8cce7550498682c536ba9663d6de45",
    ),
    "8149": (
        131088384,
        "91b916c8ac0c3fbd856a79dd7f12bdd772c6732578d32f9edd5c4e836dd0b0b8",
    ),
    "8338": (
        131088384,
        "a673435cf51c57fba06f729839d95fa5c1fce6d7541946be4e519807387c40d5",
    ),
    "8344": (
        131088384,
        "bfa2906fcac76495c276d4e31fcfabfe6bd2d0f2bcaead70d656f820a0ff21c5",
    ),
    "8349": (
        131088384,
        "44388acf78e37e9cf0491e5713f037f3625074120033ce13ef9626a6b384f39f",
    ),
    "8888": (
        131088384,
        "30aec7e554be0cdb7b4acfa6bf0e2d41a023aa57f5127baffd29d7094f956315",
    ),
}
# The loader images this route makes for Cheesecake, each by its table under
# `assets/cheesecake`: Cannoli's five, as Cannoli's route writes its recovery loader to
# `uboot_b`. The tables are Cannoli's patch logic, assembled again against Cheesecake's
# own U-Boot, whose code sits where Cannoli's does and whose strings and device tree do
# not. The five ran on one Cheesecake on 2026-12-16.
TABLES = {
    "access": "access",
    "select-a": "select-a",
    "select-b": "select-b",
    "uboot_a": "root-a",
    "uboot_b": "recovery-b",
}
# What the route needs of the OTAs, read from each payload with firebreak's own reader.
# All six builds ship one bootloader, one U-Boot, one TEE, one SCP and one MCU firmware.
NAND = Nand(
    assets=pathlib.Path(__file__).resolve().parents[1] / "assets" / "cheesecake",
    boot=BOOT,
    boot_limit=0xD0B000,
    bootloader=BRHGPTLK,
    bootloader_ask=BOOTLOADER,
    efuse_ask=EFUSE,
    fstab="fstab.mt8519",
    images=IMAGES,
    key=(
        int(
            "af0b1ad3cddf6b1ba1cb5282280c9e0867c8445394ac5a5ae9976b8fcad107c4"
            "e89052ce29be4b80a7051123e9ecd175df87d83ae08ee79f8bc5410a89173c6a"
            "78500f118d67f280b1723e21057fae868176f87c46d02eb0750aa493abbaf9e6"
            "ace03928fc443ddd9c8fee9b7c9368b6b70750f848151e8eabf569bcde3f7e78"
            "f5817f411f693a89a5bb722cac0216fe3bf35299c48509145f4730292d2b381f"
            "2c561747da5984f19d2756f100dd26d2b01f4fa590f64c39a15df2c53ea5905b"
            "ba35da516190bc9aef66616d9b5ab28df349395d90cfcc0829da25d34ef7d3d4"
            "f5e24f87846966a202d5e9e4ec01ea392abec22cd1195c548bc94e0811ccb035",
            16,
        ),
        65537,
    ),
    limits=LIMITS,
    # The recovery loader embeds the command that boots the recovery, with a size for
    # firebreak to fill in, as Cannoli's does.
    load=b"ubi read 41000000 boot_b cb6000;",
    made=CACHE / "cheesecake-made",
    order=ORDER,
    parts=CACHE / f"cheesecake-parts-{BUILD}",
    prerequisites=FIRMWARE,
    product="cheesecake",
    ramdisk_rc="init.recovery.mt8519.rc",
    recipes=TABLES,
    # The recovery boots the PVT configuration, whose device tree is the DVT's too.
    recovery_config=b"cheesecake-pvt-recovery\0",
    rollback=ROLLBACK,
    stock={
        **FIRMWARE,
        # One image in the OTA of every build, which opens NANDCFG! and declares
        # anti-rollback version 1, read from 8888's payload with firebreak's own readers
        # on 2026-12-18 and equal to the survey in cheesecake-partitions.csv.
        "boot_a": BOOT[BUILD],
        "brhgptlk": (
            245760,
            "8185fe001317a7504d7afcdbf5ddb12b236c6eaec50a0d7717bd66c0b6320af6",
        ),
        "system_a": ROOTFS[BUILD],
        "uboot_a": (
            995328,
            "7e73f554f44476c2dd429e40377e7bf913eacaf09eb71f887050e87655cc9fa7",
        ),
    },
    system_limit=131088384,
)


# All four come from Cheesecake's own release, none from Cannoli's or Brownie's: the
# daemon, the policy tool and the UBI helper hold Cannoli's programs byte for byte,
# packed again by Cheesecake's tree under names of their own.
TREE = "https://github.com/Gamer92000/twrp_device_amazon_cheesecake/releases/download/"
ADBD = Download(
    directory="cheesecake-adbd-8c38b2eb",
    name="cheesecake-adbd-8c38b2eb.zip",
    root="",
    sha256="60650dac4c5deb3d1b2526650d1a01b40816b95facef2ea8c18cfe9ec8ccca16",
    size=423864,
    url=TREE + RELEASE + "cheesecake-adbd-8c38b2eb.zip",
)
RECOVERY = Download(
    directory="twrp-cheesecake-3.7.0_9-0-2026-12-14",
    name="twrp-cheesecake-3.7.0_9-0-2026-12-14.zip",
    root="",
    sha256="cc52f48de782cd8d5fbd072031fe6db8ff328390818c9adfa68d4fad4440b630",
    size=11724340,
    url=TREE + RELEASE + "twrp-cheesecake-3.7.0_9-0-2026-12-14.zip",
)
TOOLS = Download(
    directory="cheesecake-tools-0ff82b74",
    name="cheesecake-tools-0ff82b74.zip",
    root="",
    sha256="391846d904409ee9fdc41bed77c6c296154edf527aa067892a2eed5c8c8f1fc1",
    size=163922,
    url=TREE + RELEASE + "cheesecake-tools-0ff82b74.zip",
)

UBIVOL = Download(
    name="ubivol.img",
    sha256="8b9aa06adf53a6d6eee3e76a91dbfcc14c4a5990186df1283d2f158341041eff",
    size=406036,
    url=TREE + RELEASE + "ubivol.img",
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
        Upgrade(label="bring the TEE, SCP and MCUPM up to 8888"),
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
    adb_off_builds=frozenset(BUILDS),
    builds=BUILDS,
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
            summary=f"Amazon's Fire OS BUILD, {BUILD} when left out, put back on both"
            " slots with its TEE, SCP and MCUPM where they differ, TWRP gone, keeping"
            " userdata; needs the soldered USB connection.",
            unlock=None,
        ),
        Target(
            device=CHEESECAKE,
            goal=State.UNLOCKED_BOOTED,
            installs=FireOs6(build=BUILD),
            name=FIREOS6,
            summary="root adb on the Fire OS 6 an Echo holds, in place where firebreak"
            " lists it, keeping its setup; firebreak makes the rooted system image"
            " itself, with TWRP in slot B, and an Echo on firmware no listed build"
            f" ships is upgraded to {BUILD} first, which may burn the anti-rollback"
            " eFuse.",
            unlock=BL2_CHEESECAKE_V1_0_0,
        ),
    ),
)


def nand(*, build: str = BUILD) -> Nand:
    """Give the route's table of `build`.

    Returns:
        The default build's table itself, or a copy of it with another build's boot
        image, system and directory of images, as the six ship one firmware.

    """
    if build == BUILD:
        return NAND
    return dataclasses.replace(
        NAND,
        parts=NAND.parts.with_name(f"cheesecake-parts-{build}"),
        stock={**NAND.stock, "boot_a": BOOT[build], "system_a": ROOTFS[build]},
    )
