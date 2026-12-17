from __future__ import annotations

import gzip
import hashlib
import json
import lzma
import struct
from typing import TYPE_CHECKING

import pytest
from conftest import FIT_KEY, FitTree, fit_image, pss_sign

from firebreak import cannoli_build
from firebreak.mediatek import fit
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

LOAD = b"ubi read 41000000 boot_b cb6000;"
PAYLOAD = bytes(range(256)) * 8 + LOAD + bytes(range(256)) * 8
PATCHED = b"\x00\x00\x80\x52" + PAYLOAD[4:-2] + b"\x5f\xd6"
SIGNED = b"/\0/configurations/conf-1\0/images/kernel-1\0/images/kernel-1/hash-1\0"
RESEALED = SIGNED.replace(b"/images/kernel-1", b"/images/archive/kernel-1")


@pytest.fixture(autouse=True)
def test_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cannoli_build, "KEY", FIT_KEY)


@pytest.fixture
def recipes(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    for name in cannoli_build.RECIPES.values():
        (tmp_path / (name + ".json")).write_text(json.dumps(table()))
    monkeypatch.setattr(cannoli_build, "ASSETS", tmp_path)
    return tmp_path


def boot_image(
    hashed: bytes = SIGNED,
    *,
    compression: bytes | None = b"none",
    hash_value: bool = True,
) -> bytes:
    tree = FitTree()
    tree.begin("")
    tree.begin("images")
    tree.begin("kernel-1")
    tree.prop("data", b"the stock kernel")
    tree.end()
    tree.begin("ramdisk-1")
    tree.prop("data", b"the stock ramdisk")
    if compression is not None:
        tree.prop("compression", compression + b"\0")
    if hash_value:
        tree.begin("hash-1")
        tree.prop("algo", b"sha256\0")
        tree.prop("value", hashlib.sha256(b"the stock ramdisk").digest())
        tree.end()
    tree.end()
    tree.end()
    tree.begin("configurations")
    tree.prop("default", b"stock-conf\0")
    tree.begin("conf-1")
    tree.prop("kernel-1", b"kernel-1\0")
    tree.prop("ramdisk-1", b"ramdisk-1\0")
    tree.begin("signature-1")
    tree.prop("algo", b"sha256,rsa2048\0")
    tree.prop("key-name-hint", b"dev\0")
    tree.prop("hashed-nodes", hashed)
    tree.prop("hashed-strings", struct.pack(">II", 0, len(tree.strings)))
    length = FIT_KEY[0].bit_length() // 8
    at = tree.prop("value", bytes(length))
    tree.end()
    tree.end()
    tree.end()
    tree.end()
    image = bytearray(tree.image())
    stream = fit.Fit(image).signed_stream(fit.SIGNATURE)
    image[at : at + length] = pss_sign(stream)
    return bytes(image)


def header(inode: int) -> bytes:
    return b"070701" + f"{inode:08x}".encode() + b"0" * 96


def ramdisk(drop: str = "") -> bytes:
    entries: list[tuple[str, bytes, bytes]] = [
        ("init.recovery.mt8519.rc", header(1), b"on init\n"),
        ("init.recovery.usb.rc", header(2), b"on boot\n"),
        ("prop.default", header(3), b"ro.adb.secure=1\n"),
        (
            "sbin/libclang_rt.ubsan_standalone-arm-android.so",
            header(4),
            b"the sanitizer runtime",
        ),
        ("sbin/libminuitwrp.so", header(5), b"ELF, the build's own"),
        ("sbin/permissive.sh", header(6), b"#!/sbin/sh\nsetenforce 0\n"),
        ("sbin/kept", header(7), b"left alone"),
        ("TRAILER!!!", header(8), b""),
    ]
    return gzip.compress(
        cannoli_build.write_cpio([entry for entry in entries if entry[0] != drop]),
        mtime=0,
    )


def table(size: int = 12288) -> dict[str, object]:
    return {
        "changes": [
            {"new": "00008052", "offset": 0, "old": PAYLOAD[:4].hex()},
            {"new": "5fd6", "offset": len(PAYLOAD) - 2, "old": PAYLOAD[-2:].hex()},
        ],
        "image_size": size,
        "patched_payload_sha256": hashlib.sha256(PATCHED).hexdigest(),
        "stock_payload_sha256": hashlib.sha256(PAYLOAD).hexdigest(),
    }


@pytest.mark.usefixtures("recipes")
def test_loaders_name_the_recovery_image_in_its_boot_command() -> None:
    made = cannoli_build.loaders(fit_image(PAYLOAD), 0xABCDEF)
    assert b"ubi read 41000000 boot_b abcdef;" in made["uboot_b"]
    assert LOAD not in made["uboot_b"]


@pytest.mark.parametrize(
    ("problem", "said"),
    [
        ("stock", "not the one its patches were made for"),
        ("preimage", "does not fit"),
        ("patched", "differs from the validated one"),
        ("size", "exceeds its image"),
        ("command", "boot command differs"),
        ("not-a-fit", "not the FIT its patches were made for"),
        ("no-signature", "not the FIT its patches were made for"),
        ("no-hash", "not the FIT its patches were made for"),
    ],
)
def test_loaders_refuse_what_does_not_match_their_recipes(
    recipes: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
    said: str,
) -> None:
    uboot: bytes = fit_image(PAYLOAD)
    recipe: dict[str, object] = table()
    if problem == "stock":
        recipe["stock_payload_sha256"] = "0" * 64
    elif problem == "preimage":
        recipe["changes"] = [{"new": "0000", "offset": 0, "old": "ffff"}]  # type: ignore[assignment]
    elif problem == "patched":
        recipe["patched_payload_sha256"] = "0" * 64
    elif problem == "size":
        recipe["image_size"] = 4096
    elif problem == "command":
        monkeypatch.setattr(cannoli_build, "LOAD", b"ubi read 41000000 boot_b ff0000;")
    elif problem == "not-a-fit":
        uboot = b"garbage"
    elif problem == "no-signature":
        uboot = uboot_without(signature=False)
    elif problem == "no-hash":
        uboot = uboot_without(hash_value=False)
    name = "access"
    if problem in {"command", "not-a-fit", "no-signature", "no-hash"}:
        name = "recovery-b"
    (recipes / (name + ".json")).write_text(json.dumps(recipe))
    with pytest.raises(FatalError, match=said):
        cannoli_build.loaders(uboot, 0xCA4000)


@pytest.mark.usefixtures("recipes")
def test_loaders_reseal_the_stock_loader_under_amazon_s_key() -> None:
    uboot = fit_image(PAYLOAD)
    made = cannoli_build.loaders(uboot, 0xCA4000)
    assert set(made) == set(cannoli_build.RECIPES)
    for image, data in made.items():
        assert len(data) == 12288
        final = fit.Fit(data)
        wanted = PATCHED
        if image == "uboot_b":
            wanted = PATCHED.replace(LOAD, b"ubi read 41000000 boot_b ca4000;")
        assert final.prop(fit.IMAGE, "data") == wanted
        assert (
            final.prop(fit.IMAGE + "/hash-1", "value")
            == hashlib.sha256(wanted).digest()
        )
        archive = "/images/archive"
        assert final.prop(archive + "/kernel-1", "description") == b"u-boot\0"
        assert (archive + "/kernel-1", "data") not in list(final.props)
        assert final.prop(archive + "/kernel-1/hash-1", "algo") == b"sha256\0"
        assert final.prop(fit.SIGNATURE, "hashed-nodes") == RESEALED
        assert fit.verifies(final, FIT_KEY)
        stock = fit.Fit(uboot)
        assert final.signed_stream(fit.SIGNATURE) == stock.signed_stream(fit.SIGNATURE)
    assert made["uboot_a"][-1:] == b"\xff"
    assert made["access"][-1:] == b"\0"


@pytest.mark.usefixtures("recipes")
def test_loaders_stop_when_the_resealed_signature_would_not_verify(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fit, "verifies", lambda *_: False)
    with pytest.raises(FatalError, match="Resealing changed the Cannoli loader"):
        cannoli_build.loaders(fit_image(PAYLOAD), 0xCA4000)


@pytest.mark.parametrize(
    ("blob", "said"),
    [
        (b"", "no trailer"),
        (
            b"070702"
            + b"0" * 48
            + b"00000000"
            + b"0" * 32
            + b"00000002"
            + b"0" * 8
            + b"a\0",
            "no trailer",
        ),
        (b"not cpio" + b"\0" * 103, "cpio archive"),
        (b"070701" + b"z" * 104, "damaged"),
        (b"070701" + b"0" * 104 + b"unterminated", "damaged"),
        (
            b"070701"
            + b"0" * 48
            + b"00000020"
            + b"0" * 32
            + b"00000003"
            + b"0" * 8
            + b"abc",
            "damaged",
        ),
        (
            b"070701"
            + b"0" * 48
            + b"00000020"
            + b"0" * 32
            + b"00000006"
            + b"0" * 8
            + b"name\0\0",
            "cut short",
        ),
    ],
)
def test_read_cpio_names_what_is_wrong_with_an_archive(blob: bytes, said: str) -> None:
    with pytest.raises(FatalError, match=said):
        cannoli_build.read_cpio(blob)


@pytest.mark.parametrize("declared", [b"gzip", b"lzma"])
def test_recovery_packs_lzma_under_a_none_label_whatever_the_stock_image_declared(
    declared: bytes,
) -> None:
    built = cannoli_build.recovery(
        boot_image(compression=declared),
        ramdisk(),
        b"ELF headless memory graphics",
    )
    final = fit.Fit(built)
    assert final.prop(cannoli_build.RAMDISK, "compression") == b"none\0"
    assert final.prop(cannoli_build.RAMDISK, "data")[:3] == b"\x5d\0\0"
    assert final.signed_stream(fit.SIGNATURE) == fit.Fit(
        boot_image(compression=declared)
    ).signed_stream(fit.SIGNATURE)


def test_recovery_packs_the_ramdisk_into_the_stock_boot_image() -> None:
    graphics = b"ELF" + b"headless memory graphics" + b" backend"
    built = cannoli_build.recovery(boot_image(), ramdisk(), graphics)
    assert len(built) % 4096 == 0
    assert len(built) <= cannoli_build.BOOT_LIMIT
    final = fit.Fit(built)
    assert final.prop(fit.IMAGE, "data") == b"the stock kernel"
    assert final.prop("/configurations", "default") == cannoli_build.RECOVERY
    assert final.prop(cannoli_build.RAMDISK, "compression") == b"none\0"
    stock = fit.Fit(boot_image())
    assert final.signed_stream(fit.SIGNATURE) == stock.signed_stream(fit.SIGNATURE)
    assert fit.verifies(final, FIT_KEY)
    compressed = final.prop(cannoli_build.RAMDISK, "data")
    assert (
        final.prop(cannoli_build.RAMDISK + "/hash-1", "value")
        == hashlib.sha256(compressed).digest()
    )
    assert compressed[:1] == b"\x5d"
    entries = cannoli_build.read_cpio(
        lzma.decompress(compressed, format=lzma.FORMAT_ALONE)
    )
    assert [name for name, _, _ in entries] == [
        "init.recovery.mt8519.rc",
        "init.recovery.usb.rc",
        "prop.default",
        "sbin/libminuitwrp.so",
        "sbin/permissive.sh",
        "sbin/kept",
        "sbin/cannoli-usb-bind.sh",
        "TRAILER!!!",
    ]
    assert {name: data for name, _, data in entries} == {
        "TRAILER!!!": b"",
        "init.recovery.mt8519.rc": b"\n",
        "init.recovery.usb.rc": (cannoli_build.ASSETS / "usb.rc").read_bytes(),
        "prop.default": b"ro.adb.secure=1\n\nro.adb.secure=0\nro.twrp.headless=1\n",
        "sbin/cannoli-usb-bind.sh": (cannoli_build.ASSETS / "bind.sh").read_bytes(),
        "sbin/kept": b"left alone",
        "sbin/libminuitwrp.so": graphics,
        "sbin/permissive.sh": b"#!/sbin/sh\nsetenforce 0\n",
    }
    held = {name: kept for name, kept, _ in entries}["sbin/cannoli-usb-bind.sh"]
    assert held[:54] == header(6)[:54]
    assert held[62:94] == header(6)[62:94]
    assert held[94:102] == b"00000019"
    script = (cannoli_build.ASSETS / "bind.sh").read_bytes()
    assert held[54:62] == f"{len(script):08x}".encode()


@pytest.mark.parametrize(
    ("problem", "said"),
    [
        ("graphics", "headless"),
        ("missing", "not one this route packs"),
        ("gzip", "gzip archive"),
        ("cpio", "cpio archive"),
        ("boot", "not a FIT"),
        ("hash", "not laid out"),
        ("no-compression-named", "not laid out"),
        ("signature", "Packing changed the stock boot image's signature"),
    ],
)
def test_recovery_refuses_what_it_cannot_pack(problem: str, said: str) -> None:
    boot, packed, graphics = boot_image(), ramdisk(), b"ELF headless memory graphics"
    if problem == "graphics":
        graphics = b"ELF the stock backend"
    elif problem == "missing":
        packed = ramdisk(drop="sbin/permissive.sh")
    elif problem == "gzip":
        packed = b"not compressed"
    elif problem == "cpio":
        packed = gzip.compress(b"070701" + b"z" * 104, mtime=0)
    elif problem == "boot":
        boot = b"garbage"
    elif problem == "hash":
        boot = boot_image(hash_value=False)
    elif problem == "no-compression-named":
        boot = boot_image(compression=None)
    else:
        boot = boot_image(b"/images/ramdisk-1\0/images/ramdisk-1/hash-1\0")
    with pytest.raises(FatalError, match=said):
        cannoli_build.recovery(boot, packed, graphics)


def test_the_packaged_recipes_and_assets_are_complete() -> None:
    for name in cannoli_build.RECIPES.values():
        recipe = json.loads((cannoli_build.ASSETS / (name + ".json")).read_text())
        assert len(recipe["stock_payload_sha256"]) == 64
        assert len(recipe["patched_payload_sha256"]) == 64
        assert len({change["offset"] for change in recipe["changes"]}) == len(
            recipe["changes"]
        )
        for change in recipe["changes"]:
            assert len(bytes.fromhex(change["old"])) == len(
                bytes.fromhex(change["new"])
            )
    usb = (cannoli_build.ASSETS / "usb.rc").read_bytes()
    assert usb.count(b"${ro.serialno}") == 1
    assert b"@SERIAL@" not in usb
    assert (cannoli_build.ASSETS / "bind.sh").read_bytes().startswith(b"#!/sbin/sh\n")


def test_the_packed_scripts_hold_no_carriage_return() -> None:
    # Git for Windows checks text files out as CRLF where .gitattributes does not keep
    # them LF, and a recovery that packed them starts its script `#!/sbin/sh\r`
    assets = cannoli_build.ASSETS.parent
    scripts = sorted(
        path for path in assets.glob("*/*") if path.suffix in {".sh", ".rc"}
    )
    assert [path.relative_to(assets).as_posix() for path in scripts] == [
        "brownie/bind.sh",
        "brownie/leds.sh",
        "brownie/usb.rc",
        "cannoli/bind.sh",
        "cannoli/usb.rc",
        "cheesecake/bind.sh",
        "cheesecake/usb.rc",
        "laser/bind.sh",
        "laser/usb.rc",
    ]
    for path in scripts:
        assert b"\r" not in path.read_bytes(), path


def test_write_cpio_keeps_every_header_and_round_trips() -> None:
    entries = [
        ("a", header(11), b"data"),
        ("b", header(12), b""),
        ("TRAILER!!!", header(13), b""),
    ]
    written = cannoli_build.write_cpio(entries)
    assert len(written) % 512 == 0
    assert written[6:14] == b"0000000b"
    assert written[54:62] == b"00000004"
    assert written[94:102] == b"00000002"

    def stored(entry: tuple[str, bytes, bytes]) -> tuple[str, bytes, bytes]:
        name, original, data = entry
        sized = (
            original[:54]
            + f"{len(data):08x}".encode()
            + original[62:94]
            + f"{len(name) + 1:08x}".encode()
            + original[102:]
        )
        return (name, sized, data)

    assert cannoli_build.read_cpio(written) == [stored(entry) for entry in entries]


def uboot_without(*, hash_value: bool = True, signature: bool = True) -> bytes:
    tree = FitTree()
    tree.begin("")
    tree.begin("images")
    tree.begin("kernel-1")
    tree.prop("description", b"u-boot\0")
    tree.prop("data", PAYLOAD)
    if hash_value:
        tree.begin("hash-1")
        tree.prop("algo", b"sha256\0")
        tree.prop("value", hashlib.sha256(PAYLOAD).digest())
        tree.end()
    tree.end()
    tree.end()
    tree.end()
    if signature:
        tree.begin("configurations")
        tree.begin("conf-1")
        tree.begin("signature-1")
        tree.prop("hashed-nodes", SIGNED)
        tree.prop("hashed-strings", struct.pack(">II", 0, len(tree.strings)))
        tree.end()
        tree.end()
        tree.end()
    return bytes(tree.image())
