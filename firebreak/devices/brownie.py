from __future__ import annotations

import dataclasses
import pathlib

from firebreak.cache import CACHE, Download
from firebreak.devices.authors import GAMER92000
from firebreak.devices.cannoli import Backup, LoadRam, Repack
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

BCB = "brownie-bcb-1"
# The boot image of every build ftvdb lists, by build number: the size and the SHA-256
# of each, as docs/devices.md read them. Hashing slot A's boot image against these tells
# what the Echo holds.
BOOT = {
    "6562": (
        11157504,
        "ce8582bf8b6a72350cbc37208b1f0c8601303b2cd67671689c00f6a552b1ca53",
    ),
    "8149": (
        11161600,
        "f0c3da025135e69eba80a96bf8057efc7428e6ac7c2d1353f8a9a57032d6b19f",
    ),
    "8338": (
        11161600,
        "758d48e2af6139f232039b95e384df069091701ac8912f37f5644d0466d9155c",
    ),
    "8344": (
        11161600,
        "f17732b4a7552732e4357a570deac5df222c66d55fe8419daaf733e58a9fa81d",
    ),
    "8349": (
        11161600,
        "32d150fe98eccdfbab264aea94c7c8963c9f0aa1b351dcb55aa6c951c273b69a",
    ),
    "8888": (
        11161600,
        "ac72f7403c0c8a90e2fd6aa40433ff751decee29d1b58b0193de1df066583876",
    ),
}
# Stock U-Boot resizes both boot volumes to 50 erase blocks at every boot, and attaches
# UBI with 4 KiB pages, so a block holds 253952 bytes: read from the 8349 U-Boot's code,
# and what the Echo's access loader reported for boot_a and boot_b.
BOOT_VOLUME = 50 * 0x3E000
BUILD = "8349"
BUILDS = {
    "6562": cdn_ota(
        path="2026/5/22/64c3907f-3291-4fea-9285-469d63e08453/"
        "update-kindle-brownie_mt8512_nand-NS6573_user_6562_0012853027460.bin",
        sha256="9d510ca39be8ecbe03f5c635b4aa9cbd2d4be63b81cdd6943a2167816e7dcecd",
    ),
    "8149": cdn_ota(
        path="2026/9/29/bb660fc4-68d4-4114-8381-2e91b2ded365/"
        "update-kindle-brownie_mt8512_nand-NS65741_user_8149_0013222532484.bin",
        sha256="fa6eb9f7c2f5dde6d9af7d3ca0e4cd887442be4552540c0557b8d331e2583e1e",
    ),
    "8338": cdn_ota(
        path="2026/10/14/c8b8a823-4616-4900-9e09-0e49254ea320/"
        "update-kindle-brownie_mt8512_nand-NS6575_user_8338_0013323244164.bin",
        sha256="114171a1802c6b1af2c46ad531c027bd63c8e1ab553222ea4b871ccf5addbd62",
    ),
    "8344": cdn_ota(
        path="2026/10/21/ef94c2b0-10fc-411c-bbd1-d023750a3126/"
        "update-kindle-brownie_mt8512_nand-NS6575_user_8344_0013323245700.bin",
        sha256="bf48962c398dfcc0aa2d001aaa2c90fe80f02efc8b30543ac1462da1f4e55c66",
    ),
    "8349": cdn_ota(
        path="2026/10/27/2df0b264-e5a3-4a0a-a7ef-1da810c4d422/"
        "update-kindle-brownie_mt8512_nand-NS6575_user_8349_0013323246980.bin",
        sha256="8e928cc7f1897642e2031078fd2ddb02d32b4799f6eb88a58d539360dacd59f5",
        verified=True,
    ),
    "8888": cdn_ota(
        path="2026/11/25/f5560942-1835-467b-88c2-8f8a9377f425/"
        "update-kindle-brownie_mt8512_nand-NS65751_user_8888_0013759592580.bin",
        sha256="aa4b4def7594563bb07aacff4d83ca2b52d102f9e19c235e33102e498eb8bda4",
    ),
}
# What the access loader will report for slot B, which stops a run before anything is
# flashed where it differs: both as the Echo's access loader reported them.
LIMITS = {"boot_b": BOOT_VOLUME, "uboot_b": 0xF8000}
# The sha256 of the U-Boot payload inside that OTA's uboot.img, which every patch table
# under assets/brownie names as the stock it was made for.
PAYLOAD = "7681a3b9dbefc53216933df855c200e863e834cab72e7eee601268b145a08baa"
# What the recovery loader answers once stock U-Boot's own `bcb write` returned 0 and
# its own `idme bootmode 3` did too: one character for each.
REC = "brownie-rec-11"
RELEASE = "recovery-2026-12-06/"
# What the bootloader checks against the eFuse before it starts an image, by what holds
# it: the volumes of each kind on the Echo. It refuses an image whose version is below
# the eFuse's, and raises the eFuse's to any image's that is higher, so an image of a
# kind is written only where the Echo's declares no higher version. Brownie's checks
# its TEE and its U-Boot; the route writes no TEE and no bootloader.
ROLLBACK = {"U-Boot": ("uboot_a", "uboot_b")}
# The system image of each build's OTA, as its volume takes it: the size and the SHA-256
# of each.
ROOTFS = {
    "6562": (
        124944384,
        "7b43af86c439fa6791b44040df267f6116e2a517f04a38257b038ff13137f073",
    ),
    "8149": (
        124944384,
        "c4b8820a391a0642981c22d4aad8d5a66d0b208c4724a192480bfd7d70236c64",
    ),
    "8338": (
        124944384,
        "96afeae62a574144c65791f7bd43321027e1537232336f0da4bd5cebe53d8f68",
    ),
    "8344": (
        124944384,
        "d037eff39000be516c50a561634a254a3b1cdcb0339906b5dbbc019a53fdae20",
    ),
    "8349": (
        124944384,
        "cf05be36d67b920fea1652bfc243445965607d52cd1b6a8a136fc450aa0174f5",
    ),
    "8888": (
        124944384,
        "1409a414b7f04dbe2c67eb2395a9c460ccd3a7eb4c31a582127741785aca5e0d",
    ),
}
SOLDERED_USB = (
    "This Echo's bootloader has its USB loader reached over wires soldered to its"
    " board, as Cannoli's does. Its pads are a six-pad header under the rubber foot,"
    " not Cannoli's, and one of them carries 12 V: read docs/brownie.md before"
    " soldering. A step that needs the loader asks for the Echo's power to be cut and"
    " connected again while firebreak listens for it."
)
BROWNIE = Device(
    features=frozenset({Feature.AB_SLOTS, Feature.UBI}),
    models=frozenset({"AEOBN"}),
    name="brownie",
    product="brownie",
    short_gesture=SOLDERED_USB,
    title="Echo Dot (4th Generation)",
    twrp_models=frozenset({"Brownie-TWRP", "omni_brownie"}),
    unlock_keeps_misc=True,
)
# The loader images this route makes for Brownie, each by its table under
# `assets/brownie`. The recovery loader is started in the RAM, as the slot loaders are:
# nothing of this route goes into `uboot_b`. The Echo started stock from slot B with the
# recovery loader in that volume, so stock U-Boot is asked for the recovery itself
# instead. `root-a` carries a button hook, `uboot_button.S` beside its table: a held
# volume up button makes stock U-Boot answer its own boot mode 8, in which it boots slot
# B's recovery. The Echo ran it in a loader in the RAM, and booted rooted Fire OS from
# `root-a` with it in its `uboot_a` with the button up, and TWRP with volume up held,
# and, restarted out of TWRP, rooted Fire OS again.
TABLES = {
    "access": "access",
    "recovery-b": "recovery-b",
    "select-a": "select-a",
    "uboot_a": "root-a",
}
# What the route needs of the 8349 OTA, read from its payload with firebreak's own
# reader. All six builds ship one bootloader, one U-Boot and one TEE; what an Echo on
# older firmware carries, nothing has read.
NAND = Nand(
    assets=pathlib.Path(__file__).resolve().parents[1] / "assets" / "brownie",
    boot=BOOT,
    boot_limit=BOOT_VOLUME,
    bootloader=(),
    bootloader_ask="",
    efuse_ask="",
    fstab="fstab.mt8512",
    images={"boot_a": "boot.img", "system_a": "system.img", "uboot_a": "uboot.img"},
    key=(
        int(
            "af9fbf832264b50a4efd40013a9d44f839df45bc35bb3a890d81535b9622137d"
            "78e4f304398e37933aa5d39546736993bf3bb738f9b0dba91665d6ea48a8b558"
            "05f1ff3498e78caadef71d1e23077d9f8498dc79e6f044fe22812f68479d5c03"
            "25ae44a918312594a62be37e27f8f1a4b893990f36926779d7298a7b4f17b07b"
            "dead02fa50ad88e1008a95f0ea4a96408ee8ac5dd661e7d1b38984db37d64568"
            "df048850eea65818d3dcc9e5447acb4ba2534e60b70ecdf88ad017980a0fd3e2"
            "05f7942a5fafa0f9f24e35fe5e417429a6e95328b83b859ae212e4945e6ff92d"
            "09747ce93bc585dfa33bcf255fbd8b335a9f94bd4b2e000c11ac64d8776ddbd7",
            16,
        ),
        65537,
    ),
    limits=LIMITS,
    # The recovery loader is started in the RAM and embeds no boot command, so it has no
    # size for firebreak to replace.
    load=b"",
    made=CACHE / "brownie-made",
    order=(),
    parts=CACHE / f"brownie-parts-{BUILD}",
    prerequisites={},
    product="brownie",
    ramdisk_rc="init.recovery.mt8512.rc",
    recipes=TABLES,
    # The Echo is a PVT board, as its device tree says, whose stock tree is the one this
    # configuration boots; brownie-mt8512-nand-recovery boots an MP board's.
    recovery_config=b"brownie-mt8512-nand-pvt-recovery\0",
    rollback=ROLLBACK,
    stock={
        "boot_a": BOOT[BUILD],
        "system_a": ROOTFS[BUILD],
        "uboot_a": (
            970752,
            "f36461be638c384170bf4f3bca6989d785a73d2ff1ea77a4098254366b262c78",
        ),
    },
    system_limit=124944384,
)


# All four come from Brownie's own release, none from Cannoli's: the daemon, the policy
# tool and the UBI helper hold Cannoli's programs byte for byte, packed again by
# Brownie's tree under names of their own.
TREE = "https://github.com/Gamer92000/twrp_device_amazon_brownie/releases/download/"
ADBD = Download(
    directory="brownie-adbd-8c38b2eb",
    name="brownie-adbd-8c38b2eb.zip",
    root="",
    sha256="af43539de4b110e54e79008a1e2c5fdebf710ed93d43206db5085199b99d528c",
    size=423863,
    url=TREE + RELEASE + "brownie-adbd-8c38b2eb.zip",
)
RECOVERY = Download(
    directory="twrp-brownie-3.7.0_9-0-2026-12-06",
    name="twrp-brownie-3.7.0_9-0-2026-12-06.zip",
    root="",
    sha256="86cc819d56fa5661735909558f7776ea207f4c576204dc1ad903a4080b905e3d",
    size=8348874,
    url=TREE + RELEASE + "twrp-brownie-3.7.0_9-0-2026-12-06.zip",
)
TOOLS = Download(
    directory="brownie-tools-0ff82b74",
    name="brownie-tools-0ff82b74.zip",
    root="",
    sha256="31909aedc0698392e7140b2c025e030803b69f76076de9e6ebe5881586468a82",
    size=163914,
    url=TREE + RELEASE + "brownie-tools-0ff82b74.zip",
)

UBIVOL = Download(
    name="ubivol.img",
    sha256="8b9aa06adf53a6d6eee3e76a91dbfcc14c4a5990186df1283d2f158341041eff",
    size=406036,
    url=TREE + RELEASE + "ubivol.img",
)
BL2_BROWNIE_V1_0_0 = Unlock(
    author=GAMER92000,
    device=BROWNIE,
    family="bl2",
    files={"adbd": ADBD, "tools": TOOLS, "ubivol": UBIVOL},
    plan=(
        LoadRam(image="access", product="brownie"),
        LoadRam(image="select-a", label="keep slot A selected", product=BCB),
        FastbootFlash(image="boot_b", label="write TWRP to slot B", target="boot_b"),
        LoadRam(
            image="recovery-b",
            label="select slot B and ask stock for its recovery",
            product=REC,
        ),
        Reboot(label="restart into slot B's TWRP"),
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
    device=BROWNIE,
    loader_unlock=BL2_BROWNIE_V1_0_0,
    targets=(
        Target(
            device=BROWNIE,
            goal=State.STOCK_BOOTED,
            installs=FireOs6(build=None),
            name=STOCK,
            summary=f"Amazon's Fire OS BUILD, {BUILD} when left out, put back on both"
            " slots, TWRP gone, keeping userdata, as Cannoli's route does; needs the"
            " soldered USB connection.",
            unlock=None,
        ),
        Target(
            device=BROWNIE,
            goal=State.UNLOCKED_BOOTED,
            installs=FireOs6(build=BUILD),
            name=FIREOS6,
            summary="root adb on the Fire OS 6 an Echo holds, in place where firebreak"
            " lists it, keeping its setup; firebreak makes the rooted system image"
            " itself, with TWRP in slot B, as it does for Cannoli.",
            unlock=BL2_BROWNIE_V1_0_0,
        ),
    ),
)


def nand(*, build: str = BUILD) -> Nand:
    """Give the route's table of `build`.

    Returns:
        The default build's table itself, or a copy of it with another build's boot
        image, system and directory of images, as the six ship one U-Boot.

    """
    if build == BUILD:
        return NAND
    return dataclasses.replace(
        NAND,
        parts=NAND.parts.with_name(f"brownie-parts-{build}"),
        stock={**NAND.stock, "boot_a": BOOT[build], "system_a": ROOTFS[build]},
    )
