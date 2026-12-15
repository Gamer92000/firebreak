from __future__ import annotations

import gzip
import hashlib
import json
import lzma
import pathlib
import re
import struct
import zlib
from typing import TYPE_CHECKING

from firebreak.mediatek import fit
from firebreak.ubi import require
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from firebreak.plugin import Nand

ASSETS = pathlib.Path(__file__).resolve().parent / "assets" / "cannoli"
BOOT_LIMIT = 0xD0B000
HEADLESS = b"headless memory graphics"
KEY = (
    int(
        "b38d6072bf84307b041b0f31d7a1b3b3f58b72fec233e11e2a0fa19d4501cdd3"
        "211306b536dd38b6bb4ec6e205e410551d07bdd5784cf23c8dcd5753ab0d3f0d"
        "4e3eaf31a909b6266f96cc48f6ab4063f4617b4f717695e4ed82778338e27cb6"
        "e3169eed84de3693d24a1ed5748b8a79d7d3fc17dd20a1952c4abb2dcffdb51c"
        "9fcaa7b3f828bd41ebc2806e15763fd0ca80a8bbc74396a9ae2b7026052e6b1c"
        "900892ba22b5293488323eb4a9a3ce078e3b3ef1fdcf63d60e957e6db9465e92"
        "7416872d1e25c2d6e168970a450719183742db5bb8c14ab52637451e3f8f7648"
        "4fa38a552638a2efb35c3edffd4a127a4938c24251b8b488671e8e9017180689",
        16,
    ),
    65537,
)
LOAD = b"ubi read 41000000 boot_b cb6000;"
MAX_NAME = 4096
PRODUCT = "cannoli"
RAMDISK = "/images/ramdisk-1"
RAMDISK_RC = "init.recovery.mt8519.rc"
RECIPES = {
    "access": "access",
    "select-a": "select-a",
    "select-b": "select-b",
    "uboot_a": "root-a",
    "uboot_b": "recovery-b",
}
RECOVERY = b"cannoli-pvt-aluminum-recovery\0"
REQUIRED = frozenset({
    "init.recovery.usb.rc",
    "prop.default",
    "sbin/libminuitwrp.so",
    "sbin/permissive.sh",
})
SIZE = re.compile(rb"[0-9a-f]{6};$")


def loaders(  # ruff: ignore[too-many-locals]
    uboot: bytes, recovery: int, nand: Nand | None = None
) -> dict[str, bytes]:
    assets, key, load, product = (
        (nand.assets, nand.key, nand.load, nand.product)
        if nand
        else (ASSETS, KEY, LOAD, PRODUCT)
    )
    title = product.title()
    try:
        stock = fit.Fit(uboot)
        original = stock.prop(fit.IMAGE, "data")
        stock.prop(fit.SIGNATURE, "hashed-nodes")
    except (ValueError, KeyError) as error:
        raise FatalError(
            message=f"The stock {title} loader is not the FIT its patches were made for"
        ) from error
    made = {}
    for image, name in (nand.recipes if nand and nand.recipes else RECIPES).items():
        table = assets / (name + ".json")
        require(
            table.is_file(),
            f"Firebreak has no {title} patches for the {image} loader yet; see"
            f" docs/{product}.md",
        )
        recipe = json.loads(table.read_text())
        require(
            hashlib.sha256(original).hexdigest() == recipe["stock_payload_sha256"],
            f"The stock {title} loader is not the one its patches were made for",
        )
        data = bytearray(original)
        for change in recipe["changes"]:
            offset = change["offset"]
            old, new = bytes.fromhex(change["old"]), bytes.fromhex(change["new"])
            require(
                len(old) == len(new) and data[offset : offset + len(old)] == old,
                f"A {title} loader patch does not fit the stock loader: {image}",
            )
            data[offset : offset + len(new)] = new
        require(
            hashlib.sha256(data).hexdigest() == recipe["patched_payload_sha256"],
            f"A patched {title} loader differs from the validated one: {image}",
        )
        # A recovery loader may embed the command that boots the recovery, with a
        # size to fill in, as Cannoli's does; one started in the RAM, as Brownie's
        # is, embeds nothing, and its `load` is empty.
        if name == "recovery-b" and load:
            require(SIZE.search(load), "The recovery loader's boot command differs")
            command = load[:-7] + f"{recovery:06x};".encode()
            require(data.count(load) == 1, "The recovery loader's boot command differs")
            data = data.replace(load, command)
        try:
            built = shadow(stock, bytes(data), key, title)
        except KeyError as error:
            raise FatalError(
                message=f"The stock {title} loader is not the FIT its patches were"
                " made for"
            ) from error
        require(
            len(built) <= recipe["image_size"],
            f"A {title} loader exceeds its image: {image}",
        )
        made[image] = built.ljust(
            recipe["image_size"], b"\xff" if name == "root-a" else b"\0"
        )
    return made


def read_cpio(blob: bytes) -> list[tuple[str, bytes, bytes]]:
    position, entries = 0, []
    while position + 110 <= len(blob):
        header = blob[position : position + 110]
        require(
            header[:6] in {b"070701", b"070702"},
            "The recovery ramdisk is not a cpio archive",
        )
        try:
            size = int(header[54:62], 16)
            name_size = int(header[94:102], 16)
        except ValueError as error:
            raise FatalError(
                message="The recovery ramdisk's cpio archive is damaged"
            ) from error
        name_end = position + 110 + name_size
        require(
            1 <= name_size <= MAX_NAME and name_end <= len(blob),
            "The recovery ramdisk's cpio archive is damaged",
        )
        name_raw = blob[position + 110 : name_end]
        require(
            name_raw[-1:] == b"\0", "The recovery ramdisk's cpio archive is damaged"
        )
        name = name_raw[:-1].decode(errors="replace")
        start = -(-name_end // 4) * 4
        end = start + size
        require(end <= len(blob), "The recovery ramdisk's cpio archive is cut short")
        entries.append((name, header, blob[start:end]))
        position = -(-end // 4) * 4
        if name == "TRAILER!!!":
            return entries
    raise FatalError(message="The recovery ramdisk's cpio archive has no trailer")


def rebuild(image: fit.Fit, edits: list[tuple[int, int, bytes]]) -> bytes:
    structure = bytearray(image.block)
    for start, end, value in sorted(edits, reverse=True):
        structure[start:end] = value
    shift = len(structure) - image.sz
    header = bytearray(image.data[: image.so])
    for offset, value in [
        (4, image.total + shift),
        (12, image.st + shift),
        (36, len(structure)),
    ]:
        struct.pack_into(">I", header, offset, value)
    return bytes(header) + structure + image.data[image.st : image.total]


def named_product(props: bytes, product: str) -> bytes:
    line = f"ro.product.device={product}".encode()
    entries = props.split(b"\n")
    found = False
    for at, entry in enumerate(entries):
        if entry.startswith(b"ro.product.device="):
            entries[at] = line
            found = True
    if not found:
        entries.append(line)
    return b"\n".join(entries)


def recovery(  # ruff: ignore[complex-structure,too-many-branches,too-many-locals]
    boot: bytes, ramdisk: bytes, graphics: bytes, nand: Nand | None = None
) -> bytes:
    assets, boot_limit, product, ramdisk_rc, recovery_config = (
        (
            nand.assets,
            nand.boot_limit,
            nand.product,
            nand.ramdisk_rc,
            nand.recovery_config,
        )
        if nand
        else (ASSETS, BOOT_LIMIT, PRODUCT, RAMDISK_RC, RECOVERY)
    )
    title = product.title()
    try:
        stock = fit.Fit(boot)
    except (ValueError, struct.error) as error:
        raise FatalError(
            message=f"The stock {title} boot image is not a FIT"
        ) from error
    require(
        HEADLESS in graphics, "The recovery graphics library is not the headless build"
    )
    try:
        unpacked = gzip.decompress(ramdisk)
    except (OSError, EOFError, zlib.error) as error:
        raise FatalError(
            message="The recovery ramdisk is not a gzip archive"
        ) from error
    entries = read_cpio(unpacked)
    headers = {name: header for name, header, _ in entries}
    require(
        REQUIRED.issubset(headers) and ramdisk_rc in headers,
        "The recovery ramdisk is not one this route packs",
    )
    changed = []
    for name, header, original in entries:
        if name == "sbin/libclang_rt.ubsan_standalone-arm-android.so":
            continue
        data = original
        if name == "init.recovery.usb.rc":
            data = (assets / "usb.rc").read_bytes()
        elif name == ramdisk_rc:
            data = b"\n"
        elif name == "prop.default":
            data = named_product(data, product)
            data += b"\nro.adb.secure=0\nro.twrp.headless=1\n"
        elif name == "sbin/libminuitwrp.so":
            data = graphics
        elif name == "TRAILER!!!":
            # What the USB init file starts, each with the header of the ramdisk's own
            # script: the bind, and the light ring of an Echo that has a script for it.
            scripts = [("usb-bind", "bind.sh")]
            if (assets / "leds.sh").is_file():
                scripts.append(("leds", "leds.sh"))
            for script, asset in scripts:
                changed.append((
                    f"sbin/{product}-{script}.sh",
                    headers["sbin/permissive.sh"],
                    (assets / asset).read_bytes(),
                ))
        changed.append((name, header, data))
    edits = []
    try:
        packed = write_cpio(changed)
        compressed = lzma.compress(packed, format=lzma.FORMAT_ALONE, preset=9)
        for node, prop, value in [
            (RAMDISK, "compression", b"none\0"),
            (RAMDISK, "data", compressed),
            (RAMDISK + "/hash-1", "value", hashlib.sha256(compressed).digest()),
            ("/configurations", "default", recovery_config),
        ]:
            replacement, (start, end) = stock.prop_replace(node, prop, value)
            edits.append((start, end, replacement))
    except KeyError as error:
        raise FatalError(
            message=f"The stock {title} boot image is not laid out as the one this"
            " route packs"
        ) from error
    built = rebuild(stock, edits)
    built += b"\0" * (-len(built) % 4096)
    final = fit.Fit(built)
    for node in stock.nodes:
        if node.endswith("/signature-1"):
            require(
                stock.signed_stream(node) == final.signed_stream(node),
                "Packing changed the stock boot image's signature",
            )
    require(len(built) <= boot_limit, "The recovery image exceeds its volume")
    return built


def shadow(
    stock: fit.Fit,
    payload: bytes,
    key: tuple[int, int] = KEY,
    title: str = PRODUCT.title(),
) -> bytes:
    start, end = stock.nodes[fit.IMAGE]
    selected = bytearray(stock.block[start:end])
    for node, prop, value in [
        (fit.IMAGE, "data", payload),
        (fit.IMAGE + "/hash-1", "value", hashlib.sha256(payload).digest()),
    ]:
        offset = stock.props[node, prop][2] - start
        selected[offset : offset + len(value)] = value
    after, before, _, _ = stock.props[fit.IMAGE, "data"]
    archive = stock.block[start:after] + stock.block[before:end]
    replacement = (
        bytes(selected)
        + struct.pack(">I", fit.BEGIN_NODE)
        + b"archive\0"
        + archive
        + struct.pack(">II", fit.NOP, fit.END_NODE)
    )
    nodes = stock.prop(fit.SIGNATURE, "hashed-nodes").replace(
        b"/images/kernel-1", b"/images/archive/kernel-1"
    )
    signature, (first, last) = stock.prop_replace(fit.SIGNATURE, "hashed-nodes", nodes)
    output = rebuild(stock, [(start, end, replacement), (first, last, signature)])
    output += b"\0" * (-len(output) % 4096)
    final = fit.Fit(output)
    require(
        final.signed_stream(fit.SIGNATURE) == stock.signed_stream(fit.SIGNATURE)
        and fit.verifies(final, key),
        f"Resealing changed the {title} loader's signature",
    )
    require(
        final.prop(fit.IMAGE, "data") == payload
        and final.prop(fit.IMAGE + "/hash-1", "value")
        == hashlib.sha256(payload).digest(),
        "Resealing changed the Cannoli loader's payload",
    )
    return output


def write_cpio(entries: list[tuple[str, bytes, bytes]]) -> bytes:
    out = bytearray()
    for name, original, data in entries:
        encoded = name.encode() + b"\0"
        header = bytearray(original)
        header[54:62] = f"{len(data):08x}".encode()
        header[94:102] = f"{len(encoded):08x}".encode()
        out += header + encoded
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(out) % 4)
    out += b"\0" * (-len(out) % 512)
    return bytes(out)
