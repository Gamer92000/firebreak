from __future__ import annotations

from firebreak.cache import Download
from firebreak.devices.authors import RORTIZ2
from firebreak.plugin import (
    BOOT0,
    ClearBoot0Header,
    Device,
    DeviceConfig,
    FastbootFlash,
    Feature,
    ForceFastboot,
    OneSlot,
    Reboot,
    Target,
    Unlock,
    Write,
    ZeroRpmb,
)
from firebreak.states import State
from firebreak.targets import FIREOS6, STOCK
from firebreak.updates import cdn_ota

BUILD = "0013759593604"
BUILDS = {
    "8892": cdn_ota(
        path="2026/12/7/5f31a6aa-3f46-4927-9859-92cdbe4675a2/update-kindle-cronos-NS65751_user_8892_0013759593604.bin",
        sha256="6319b535a11cbab4d8d2a3331c894698f7dd80796fb5029547d9dcc70a621c03",
        verified=True,
    ),
}
CRONOS = Device(
    fastboot_mode=(
        "Unplug the USB cable and the power cable. Plug the power cable back in"
        " while you hold all three buttons on top: volume up, volume down and"
        " mute. Let go when the screen shows FASTBOOT mode, then plug the USB"
        " cable back in."
    ),
    features=frozenset({Feature.BOOT0, Feature.RPMB}),
    full_restore=False,
    hides_updater=False,
    models=frozenset({"AEOCN"}),
    name="cronos",
    product="CRONOS",
    thread="https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-show-5-2nd-gen-2021-cronos.4772596/",
    title="Echo Show 5 (2nd Generation)",
    twrp_models=frozenset({"Echo Show 5"}),
)
SOURCE = Download(
    browser=True,
    directory="cronos-v2.0.2",
    mirror=True,
    name="amonet-cronos-v2.0.2.zip",
    sha256="7d0139c3122f926e4c9cee62013077570aa8d6e1bb00fbd93721810a1a72972d",
    size=44226582,
    url="https://xdaforums.com/attachments/amonet-cronos-v2-0-2-zip.6404643/",
)
AMONET_V2_0_2 = Unlock(
    author=RORTIZ2,
    device=CRONOS,
    family="amonet",
    plan=(
        ClearBoot0Header(),
        ZeroRpmb(expect=b"AMZN"),
        Write(image="bin/tz.img", label="write the TEE", target="tee2"),
        Write(image="bin/lk.bin", label="write the bootloader", target="lk"),
        Write(image="bin/cronos-kaeru.bin", label="write kaeru", target="expdb"),
        Write(
            image="bin/tee-payload.bin", label="write the TEE payload", target="tee1"
        ),
        Write(
            image="bin/preloader.img",
            label="write the preloader",
            target=BOOT0,
            unrecoverable=True,
        ),
        ForceFastboot(target="MISC"),
        Reboot(),
        FastbootFlash(image="bin/twrp.img", label="write TWRP", target="recovery"),
        FastbootFlash(image="bin/twrp.img", label="write TWRP", target="swdl"),
        Reboot(into="recovery", label="reboot into recovery"),
    ),
    requires=frozenset({Feature.BOOT0, Feature.RPMB}),
    source=SOURCE,
    version="2.0.2",
)
VERSION = "8892"
FIREOS = BUILDS[VERSION]
CONFIG = DeviceConfig(
    builds=BUILDS,
    default_build=VERSION,
    default_target=FIREOS6,
    device=CRONOS,
    fastbrick=AMONET_V2_0_2,
    lk_values=frozenset({"3c87b1c-20220128_013456", "44072a3-20240709_162755"}),
    targets=(
        Target(
            device=CRONOS,
            goal=State.STOCK_BOOTED,
            installs=OneSlot(build=BUILD, package=FIREOS),
            name=STOCK,
            summary=f"Amazon's Fire OS BUILD, {VERSION} when left out, which erases"
            " the whole Echo.",
            unlock=None,
        ),
        Target(
            device=CRONOS,
            goal=State.ROOTED,
            installs=OneSlot(build=BUILD, package=FIREOS),
            name=FIREOS6,
            summary=f"root adb on Fire OS 6 {VERSION}, installed over an older"
            " build if need be, which keeps the Echo's setup; with"
            " --factory-reset, the Echo erased.",
            unlock=AMONET_V2_0_2,
        ),
    ),
)
