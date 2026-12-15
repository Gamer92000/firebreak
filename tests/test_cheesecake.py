from __future__ import annotations

import json
import pathlib

from firebreak.devices import BUILDS
from firebreak.devices import cheesecake as declaration


def test_the_device_is_declared() -> None:
    assert declaration.CHEESECAKE.name == "cheesecake"
    assert declaration.CHEESECAKE.models == {"AEOCZ"}
    assert declaration.NAND.product == "cheesecake"
    assert declaration.NAND.fstab == "fstab.mt8519"
    assert declaration.NAND.recovery_config == b"cheesecake-pvt-recovery\0"
    assert declaration.NAND.efuse_ask == ""
    assert set(declaration.NAND.prerequisites) == {"mcupm_a", "scp_a", "tee1", "tee2"}


def test_the_plan_is_cannoli_s() -> None:
    plan = declaration.BL2_CHEESECAKE_V1_0_0.plan
    assert [type(step).__name__ for step in plan] == [
        "LoadRam",  # access
        "LoadRam",  # select-a
        "FastbootFlash",  # boot_b: TWRP
        "FastbootFlash",  # uboot_b: the recovery loader
        "LoadRam",  # select-b
        "Reboot",
        "Upgrade",
        "Backup",
        "Repack",
        "Write",  # system_a
        "Write",  # boot_a
        "Write",  # uboot_a
        "LoadRam",  # select-a
        "Reboot",
    ]
    assert plan[0].product == "cheesecake"
    selects = [
        step
        for step in plan
        if type(step).__name__ == "LoadRam" and step.product != "cheesecake"
    ]
    assert all(step.product == declaration.BCB for step in selects)


def test_the_tables_exist_and_are_well_formed() -> None:
    assets = pathlib.Path(declaration.NAND.assets)
    stocks = set()
    for name in declaration.NAND.recipes.values():
        table = json.loads((assets / (name + ".json")).read_text())
        stocks.add(table["stock_payload_sha256"])
        assert len(table["patched_payload_sha256"]) == 64
        for change in table["changes"]:
            old = bytes.fromhex(change["old"])
            assert len(old) == len(bytes.fromhex(change["new"]))
        assert table["image_size"] > 0
    assert len(stocks) == 1


def test_the_ota_is_amazon_s_own_and_pinned() -> None:
    ota = BUILDS[declaration.CHEESECAKE][declaration.BUILD]
    assert ota.name == (
        "update-kindle-cheesecake-NS6575_user_8349_0013323246980.bin"
    )
    assert ota.sha256 == (
        "5d500609b358f49cdaac6b8331a453f80922b398371d7fef86f61189258c5d5f"
    )
