from __future__ import annotations

import hashlib
import pathlib
import shutil
import struct
import subprocess
import sys

import pytest
from conftest import (
    EXT4_REFERENCE,
    EXT4_SHA256,
    EXT4_SIZE,
    EXT4_STOCK_BLOCK_REFERENCE,
    EXT4_STOCK_BLOCK_SHA256,
    EXT4_STOCK_BLOCK_SIZE,
)

from firebreak import ext4, squashfs
from firebreak.ui import FatalError

FIXTURE = str(pathlib.Path(__file__).with_name("ext4_fixture.sh"))
IMAGES = {"1 KiB blocks": EXT4_REFERENCE, "4 KiB blocks": EXT4_STOCK_BLOCK_REFERENCE}
LABEL = b"security.selinux"
NEEDS_E2FSPROGS = pytest.mark.skipif(
    condition=shutil.which("e2fsck") is None, reason="e2fsprogs is not installed"
)
NOISE = b"firebreak's noise, over and over again. It fills a file.\n"
STAMP = 1793064334


# What e2fsck has to say about an image: its exit code, and each line it asks to fix.
def asks_to_fix(path: pathlib.Path) -> tuple[int, list[str]]:
    ran = subprocess.run(
        [shutil.which("e2fsck"), "-fn", str(path)],
        capture_output=True,
        check=False,
        text=True,
    )
    lines = [
        line
        for line in (ran.stdout + ran.stderr).splitlines()
        if line and not line.startswith(("e2fsck", "Pass", "Fix?", "/"))
    ]
    return ran.returncode, lines


# The blocks of every directory in the image, and of its extent trees.
def directory_blocks(image: ext4.Image, ino: int = ext4.ROOT) -> set[int]:
    raw = image.inode(ino)
    if ext4.word(raw, 0, 2) & 0xF000 != 0x4000:
        return set()
    found = {number for number in ext4.blocks_of(image, raw) if number >= 0}
    found |= set(image.indexes(raw[0x28:0x64]))
    for child in image.children(raw).values():
        found |= directory_blocks(image, child)
    return found


# Every kind of change the route makes to the stock image, and more besides.
def edited(tree: squashfs.Node, step: int) -> squashfs.Node:
    tree.put("big.txt", noise(103 * step + 12345), like="big.txt")
    tree.put("big.txt", noise(40 * step), like="big.txt")
    tree.put("hassmic/deep/deeper/inside.bin", noise(30 * step), like="big.txt")
    tree.put(
        "hassmic/" + "x" * 250,
        b"long name\n",
        label=b"u:object_r:adb_keys_file:s0",
        like="tiny.txt",
    )
    tree.put("hassmic/deep/deeper/empty", b"", like="tiny.txt")
    tree.at("hassmic/deep/deeper/inside.bin").mode = 0o600
    tree.put("newdir/child", b"child\n", like="tiny.txt")
    tree.put("tiny.txt", b"shorter\n", like="tiny.txt")
    tree.put("tiny.txt", b"", like="tiny.txt")
    tree.put("hard", b"", like="hard")
    for index in range(40):
        tree.put(f"wide/zz-{index:04}", b"z\n", like="tiny.txt")
    tree.at("dir").mtime = STAMP + 1
    return tree


# The image's tree with a new directory of a hundred long names in it.
def grown(data: bytes) -> squashfs.Node:
    tree = ext4.read(data)
    hold(tree, "fresh", "tiny.txt")
    for index in range(100):
        tree.put(f"fresh/name-{index:05}" + "x" * 60, b"", like="tiny.txt")
    return tree


# Every block the writes to come hand out.
def handed(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    found: set[int] = set()
    original = ext4.Editor.give

    def give(self: ext4.Editor, count: int) -> list[tuple[int, int]]:
        runs = original(self, count)
        found.update(
            start + offset for start, length in runs for offset in range(length)
        )
        return runs

    monkeypatch.setattr(ext4.Editor, "give", give)
    return found


# A directory at `path`, made where there is none, looking like the node `model`.
def hold(tree: squashfs.Node, path: str, model: str) -> squashfs.Node:
    holder = tree
    for part in path.split("/"):
        if part not in holder.children:
            shape = tree.at(model)
            holder.children[part] = squashfs.Node(
                squashfs.Kind.DIR,
                0o755,
                shape.uid,
                shape.gid,
                shape.mtime,
                xattrs=shape.xattrs,
            )
        holder = holder.children[part]
    return holder


# The inode of the node at `path`, and where it lies in the image.
def inode_of(image: ext4.Image, path: str) -> tuple[int, int]:
    ino = ext4.ROOT
    for part in path.split("/"):
        ino = image.children(image.inode(ino))[part]
    group, index = divmod(ino - 1, image.inodes_per_group)
    table = ext4.word(image.descriptor(group), 8, 4) * image.size
    return ino, table + index * image.inode_size


# `length` bytes that are not zeros, to fill a file with.
def noise(length: int) -> bytes:
    return (NOISE * (-(-length // len(NOISE))))[:length]


# The image with the bytes `raw` written at `at`.
def patched(data: bytes, at: int, raw: bytes) -> bytearray:
    out = bytearray(data)
    out[at : at + len(raw)] = raw
    return out


# The image's tree with the route's changes made to it, ready to be written.
def ready(data: bytes) -> squashfs.Node:
    tree = ext4.read(data)
    hold(tree, "hassmic/deep/deeper", "tiny.txt")
    hold(tree, "newdir", "tiny.txt")
    return edited(tree, ext4.Image(data).size)


# The blocks that differ between two images and are none of what a write may touch.
def stray(before: bytes, after: bytes, given: set[int]) -> set[int]:
    one, two = ext4.Image(before), ext4.Image(after)
    step = one.size
    changed = {
        number
        for number in range(len(before) // step)
        if before[number * step : (number + 1) * step]
        != after[number * step : (number + 1) * step]
    }
    allowed = given | directory_blocks(two) | {one.first}
    allowed |= set(range(one.first + 1, one.first + 1 + -(-32 * one.groups // step)))
    for group in range(one.groups):
        desc = one.descriptor(group)
        table = ext4.word(desc, 8, 4)
        allowed |= {ext4.word(desc, 0, 4), ext4.word(desc, 4, 4)}
        if not ext4.word(desc, 0x12, 2) & ext4.INODE_UNINIT:
            allowed |= set(
                range(table, table + one.inodes_per_group * one.inode_size // step)
            )
        if group in one.backups:
            allowed |= {one.first + group * one.per_group + offset for offset in (0, 1)}
    return changed - allowed


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_a_block_the_bitmap_says_is_free_is_not_dropped(data: bytes) -> None:
    image = ext4.Image(data)
    number = ext4.blocks_of(image, image.inode(inode_of(image, "big.txt")[0]))[0]
    group, bit = divmod(number - image.first, image.per_group)
    at = ext4.word(image.descriptor(group), 0, 4) * image.size + bit // 8
    crafted = bytearray(data)
    crafted[at] &= ~(1 << (bit & 7))
    tree = ext4.read(bytes(crafted))
    tree.put("big.txt", b"changed\n", like="big.txt")
    with pytest.raises(FatalError, match="a file names a free block"):
        ext4.write(tree)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_a_damaged_image_is_named_where_it_is_damaged(data: bytes) -> None:
    image = ext4.Image(data)
    big = inode_of(image, "big.txt")[1]
    holed = inode_of(image, "holed.bin")[1]
    tiny = inode_of(image, "tiny.txt")[1] + ext4.OLD_INODE + image.extra
    attributes = ext4.word(image.inode(inode_of(image, "random.bin")[0]), 0x68, 4)
    root = ext4.blocks_of(image, image.inode(ext4.ROOT))[0] * image.size
    cases = [
        (1024 + 0x38, b"\0\0", "is not an ext4 filesystem"),
        (1024 + 0x18, struct.pack("<I", 4), "its block size differs"),
        (1024 + 0x5C, struct.pack("<I", ext4.COMPAT | 0x20), "a compat feature"),
        (1024 + 0x60, struct.pack("<I", ext4.INCOMPAT | 0x4), "an incompat feature"),
        (1024 + 0x64, struct.pack("<I", ext4.RO_COMPAT | 0x400), "a ro_compat feature"),
        (
            1024 + 0x60,
            struct.pack("<I", ext4.INCOMPAT & ~ext4.EXTENT_FILES),
            "has no extents",
        ),
        (1024 + 0x3A, b"\0\0", "is not clean"),
        (1024 + 0xFE, struct.pack("<H", 64), "descriptors are not 32 bytes"),
        (1024 + 0x28, bytes(4), "its inode table differs"),
        (
            image.gdt + 0x1E,
            bytes([image.descriptor(0)[0x1E] ^ 0xFF]),
            "descriptor's checksum differs",
        ),
        (big + 0x20, bytes(4), "is not mapped by extents"),
        (big + 0x28, b"\0\0", "an extent header differs"),
        (big + 0x2A, struct.pack("<H", 5), "an extent tree is cut short"),
        (big + 0x2E, b"\x01", "an extent"),
        (holed + 0x28 + 24, bytes(4), "a file's extents overlap"),
        (root + 16, struct.pack("<H", 4), "a directory entry differs"),
        (inode_of(image, "fifo")[1], b"\0\0", "an inode is of no kind ext4 has"),
        (tiny + 5, b"\0", "an attribute differs"),
        (tiny + 6, b"\xff\xff", "an attribute differs"),
        (attributes * image.size, b"\0\0\0\0", "an attribute block's magic differs"),
    ]
    for at, raw, message in cases:
        with pytest.raises(FatalError, match=message):
            ext4.read(bytes(patched(data, at, raw)))
    with pytest.raises(FatalError, match="it is too short"):
        ext4.read(data[:2048])


@NEEDS_E2FSPROGS
@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_a_file_whose_attributes_lie_in_a_block_keeps_it_through_a_rewrite(
    data: bytes, tmp_path: pathlib.Path
) -> None:
    image = ext4.Image(data)
    tree = ext4.read(data)
    tree.put("random.bin", noise(3 * image.size + 7), like="random.bin")
    after = ext4.write(tree)
    again = ext4.read(after)
    ext4.same(tree, again)
    assert again.at("random.bin").xattrs == tree.at("random.bin").xattrs
    two = ext4.Image(after)
    raw = two.inode(inode_of(two, "random.bin")[0])
    counted = len(ext4.blocks_of(two, raw)) + len(two.indexes(raw[0x28:0x64])) + 1
    assert ext4.word(raw, 0x1C, 4) == counted * image.size // 512
    out = tmp_path / "written.ext4"
    out.write_bytes(after)
    assert asks_to_fix(out) == (0, [])
    again.at("random.bin").xattrs = ()
    with pytest.raises(FatalError, match=r"random\.bin differs in its xattrs"):
        ext4.same(tree, again)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_a_new_directory_outgrows_its_first_block_cleanly(
    data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = ext4.Image(data)
    tree = grown(data)
    given = handed(monkeypatch)
    after = ext4.write(tree)
    two = ext4.Image(after)
    fresh = two.inode(inode_of(two, "fresh")[0])
    size = ext4.word(fresh, 4, 4)
    assert size % image.size == 0
    assert size > image.size
    assert set(two.children(fresh)) == set(tree.at("fresh").children)
    assert sorted(ext4.blocks_of(two, fresh)) == sorted(set(ext4.blocks_of(two, fresh)))
    assert len(ext4.blocks_of(two, fresh)) == size // image.size
    squashfs.same(tree, ext4.read(after))
    assert not stray(data, after, given)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_a_new_node_takes_its_owner_mode_and_label_from_its_model(data: bytes) -> None:
    tree = ext4.read(data)
    tree.put(
        "modelled", b"modelled\n", label=b"u:object_r:system_file:s0", like="big.txt"
    )
    tree.at("modelled").mode = 0o755
    node = ext4.read(ext4.write(tree)).at("modelled")
    assert (node.mode, node.uid, node.gid, node.mtime) == (0o755, 0, 0, STAMP)
    assert node.xattrs == ((LABEL, b"u:object_r:system_file:s0"),)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_an_entry_with_no_inode_is_skipped_and_a_hole_in_a_directory_is_refused(
    data: bytes,
) -> None:
    image = ext4.Image(data)
    root = ext4.blocks_of(image, image.inode(ext4.ROOT))[0] * image.size
    entry = data.find(b"big.txt", root, root + image.size) - 8
    assert "big.txt" not in ext4.read(bytes(patched(data, entry, bytes(4)))).children
    flat = inode_of(image, "emptydir")[1]
    assert (
        ext4.EXTENT_HEADER.unpack_from(
            image.inode(inode_of(image, "emptydir")[0]), 0x28
        )[3]
        == 0
    )
    holed = bytearray(data)
    struct.pack_into("<H", holed, flat + 0x28 + 12 + 4, ext4.LONGEST | 1)
    with pytest.raises(FatalError, match="a directory entry differs"):
        ext4.read(bytes(holed))
    editor = ext4.Editor(holed)
    with pytest.raises(FatalError, match="a directory has a hole"):
        editor.add(inode_of(image, "emptydir")[0], "new", 12, squashfs.Kind.FILE)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_an_extent_tree_grows_a_level_every_block_of_entries(
    data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = ext4.Editor(bytearray(data))
    given = handed(monkeypatch)
    per_block = (editor.size - 12) // 12
    runs = [(number, 1) for number in range(4 * per_block + 1)]
    count, root = ext4.extent_tree(editor, runs)
    # Five blocks of entries at the leaves, too many for a root of four: one above them.
    assert count == len(given) == 6
    assert ext4.EXTENT_HEADER.unpack_from(root)[3] == 2
    assert editor.extents(root) == [
        (number, 1, number) for number in range(4 * per_block + 1)
    ]
    assert sorted(editor.indexes(root)) == sorted(given)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_an_image_is_read_as_a_tree_of_every_kind(data: bytes) -> None:
    tree = ext4.read(data)
    assert tree.image == data
    assert (tree.kind, tree.mode, tree.uid, tree.gid) == (
        squashfs.Kind.DIR,
        0o755,
        0,
        0,
    )
    assert set(tree.children) == {
        "big.txt",
        "dir",
        "empty",
        "emptydir",
        "fifo",
        "hard",
        "holed.bin",
        "link",
        "long.link",
        "lost+found",
        "random.bin",
        "slow.link",
        "suid.bin",
        "swiss",
        "tiny.txt",
        "wide",
        "zeros.bin",
    }
    tiny = tree.at("tiny.txt")
    assert (tiny.kind, tiny.mode, tiny.mtime, tiny.content) == (
        squashfs.Kind.FILE,
        0o644,
        STAMP,
        b"tiny\n",
    )
    assert tiny.xattrs == ((LABEL, b"u:object_r:system_file:s0"),)
    assert tree.at("hard").content == b"tiny\n"
    assert tree.at("hard").xattrs == tiny.xattrs
    assert (tree.at("link").kind, tree.at("link").content) == (
        squashfs.Kind.SYMLINK,
        b"tiny.txt",
    )
    assert tree.at("long.link").content == b"dir/deep/inside.txt"
    assert tree.at("slow.link").content == (
        b"dir/deep/inside.txt-that-takes-more-than-the-sixty-bytes-an-inode-keeps"
    )
    assert tree.at("fifo").kind is squashfs.Kind.FIFO
    assert tree.at("empty").content == b""
    assert tree.at("zeros.bin").content == bytes(2048)
    assert tree.at("holed.bin").content == b"x" * 4096 + bytes(8192) + b"y" * 4096
    assert tree.at("big.txt").content == (
        b"the quick brown fox jumps over the lazy dog\n" * 2439
    )
    assert (
        hashlib.sha256(tree.at("random.bin").content).hexdigest()
        == "df024acbdb100e59dcda43c2872a2b193039686d2d4cbb033a1a5d51246c382e"
    )
    assert tree.at("suid.bin").mode == 0o4750
    assert tree.at("suid.bin").xattrs == (
        (b"security.capability", b"\x01\x00\x00\x02\x00\x00\x80\x00" + bytes(12)),
    )
    assert tree.at("random.bin").xattrs == (
        (LABEL, b"u:object_r:rootfs:s0"),
        (b"user.a", b"a" * 60),
        (b"user.b", b"b" * 60),
    )
    assert tree.at("dir").xattrs == ((LABEL, b"u:object_r:system_file:s0"),)
    assert len(tree.at("dir").children) == 121
    assert tree.at("dir/f001").content == b"001\n"
    assert tree.at("dir/deep/inside.txt").content == b"inside\n"
    assert len(tree.at("wide").children) == 300
    assert tree.at("wide/name-of-a-file-that-is-long-300").content == b"300\n"
    assert len(tree.at("swiss").children) == 200
    assert "b001" in tree.at("swiss").children
    assert "b002" not in tree.at("swiss").children
    assert tree.at("swiss/b001").content == b"block 001 of swiss cheese\n".ljust(
        1024, b"\0"
    )
    assert tree.at("emptydir").children == {}
    assert tree.at("lost+found").children == {}
    assert tree.at("lost+found").mode == 0o700


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_an_inode_taken_past_a_group_s_lazy_boundary_pulls_the_boundary_after_it(
    data: bytes,
) -> None:
    desc = ext4.Image(data).descriptor(2)
    assert ext4.word(desc, 0x0E, 2) == ext4.word(desc, 0x1C, 2) == 120
    tree = ext4.read(data)
    tree.put("new", b"new\n", like="tiny.txt")
    after = ext4.Image(ext4.write(tree))
    ino, _ = inode_of(after, "new")
    index = (ino - 1) % after.inodes_per_group
    assert (ino - 1) // after.inodes_per_group == 2
    assert index >= 256 - 120
    unused = ext4.word(after.descriptor(2), 0x1C, 2)
    assert unused == 256 - index - 1
    used = int.from_bytes(after.block(ext4.word(after.descriptor(2), 4, 4)), "little")
    assert not used & (((1 << unused) - 1) << (256 - unused))


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_an_uninitialised_group_is_left_alone_and_its_blocks_are_not_taken(
    data: bytes,
) -> None:
    image = ext4.Image(data)
    richest = max(
        range(1, image.groups),
        key=lambda group: ext4.word(image.descriptor(group), 0x0C, 2),
    )
    desc = bytearray(image.descriptor(richest))
    struct.pack_into("<H", desc, 0x12, ext4.word(desc, 0x12, 2) | ext4.BLOCK_UNINIT)
    struct.pack_into("<H", desc, 0x1E, image.checksum(richest, desc))
    crafted = bytes(patched(data, image.gdt + 32 * richest, bytes(desc)))
    image = ext4.Image(crafted)
    room = ext4.word(crafted, 1024 + 0x0C, 4) - ext4.word(
        image.descriptor(richest), 0x0C, 2
    )
    content = bytes((room - 8) * image.size)

    def written(more: bytes) -> bytes:
        tree = ext4.read(crafted)
        tree.put("fits", content, like="tiny.txt")
        tree.put("one-more", more, like="tiny.txt")
        return ext4.write(tree)

    after = written(b"")
    assert ext4.read(after).at("fits").content == content
    at = image.gdt + 32 * richest
    assert after[at : at + 32] == crafted[at : at + 32]
    bitmap = ext4.word(image.descriptor(richest), 0, 4) * image.size
    assert after[bitmap : bitmap + image.size] == crafted[bitmap : bitmap + image.size]
    with pytest.raises(FatalError, match="no room left"):
        written(bytes(16 * image.size))


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_bitmap_padding_stays_and_no_block_beyond_the_last_group_is_given(
    data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = ext4.Image(data)
    given = handed(monkeypatch)
    after = ext4.write(ready(data))
    two = ext4.Image(after)
    for group in range(image.groups):
        desc = image.descriptor(group)
        width = min(
            image.per_group, image.blocks - image.first - group * image.per_group
        )
        for bitmap, real in (
            (ext4.word(desc, 0, 4), width),
            (ext4.word(desc, 4, 4), image.inodes_per_group),
        ):
            assert image.block(bitmap)[real // 8 :] == two.block(bitmap)[real // 8 :]
    assert max(given) < image.blocks
    last = image.first + (image.groups - 1) * image.per_group
    short = min(image.per_group, image.blocks - last)
    assert not given & set(range(last + short, last + image.per_group))


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_device_numbers_are_decoded_both_ways(data: bytes) -> None:
    image = ext4.Image(data)
    at = inode_of(image, "fifo")[1]
    old = patched(data, at, struct.pack("<HH", ext4.CHAR | 0o600, 0))
    struct.pack_into("<I", old, at + 0x28, 0x105)
    new = patched(data, at, struct.pack("<HH", ext4.DEVICE | 0o660, 0))
    struct.pack_into(
        "<II", new, at + 0x28, 0, 600 << 8 | (300 & 0xFF) | (300 >> 8 << 20)
    )
    node = ext4.read(bytes(new)).at("fifo")
    assert (node.kind, node.mode, node.major, node.minor) == (
        squashfs.Kind.BLOCK,
        0o660,
        600,
        300,
    )
    node = ext4.read(bytes(old)).at("fifo")
    assert (node.kind, node.major, node.minor) == (squashfs.Kind.CHAR, 1, 5)
    image.inode_size = ext4.OLD_INODE
    assert image.attributes(bytes(ext4.OLD_INODE)) == ()


@NEEDS_E2FSPROGS
@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_e2fsck_finds_nothing_to_fix_in_a_committed_image(
    data: bytes, tmp_path: pathlib.Path
) -> None:
    out = tmp_path / "stock.ext4"
    out.write_bytes(data)
    assert asks_to_fix(out) == (0, [])


@NEEDS_E2FSPROGS
@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_e2fsck_finds_nothing_to_fix_in_a_written_image(
    data: bytes, tmp_path: pathlib.Path
) -> None:
    out = tmp_path / "written.ext4"
    out.write_bytes(ext4.write(ready(data)))
    assert asks_to_fix(out) == (0, [])
    out.write_bytes(ext4.write(grown(data)))
    assert asks_to_fix(out) == (0, [])


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_every_change_is_written_into_the_stock_image_in_place(
    data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = ready(data)
    stock = ext4.read(data)
    given = handed(monkeypatch)
    after = ext4.write(tree)
    assert len(after) == len(data)
    assert tree.image == b""
    again = ext4.read(after)
    squashfs.same(tree, again)
    assert again.at("hassmic/deep/deeper/inside.bin").mode == 0o600
    assert again.at("hassmic/" + "x" * 250).xattrs == (
        (LABEL, b"u:object_r:adb_keys_file:s0"),
    )
    assert again.at("hassmic/deep/deeper/empty").content == b""
    assert again.at("tiny.txt").content == again.at("hard").content == b""
    assert again.at("dir").mtime == STAMP + 1
    for name in (
        "random.bin",
        "suid.bin",
        "holed.bin",
        "link",
        "slow.link",
        "fifo",
        "dir/deep/inside.txt",
        "swiss/b003",
        "zeros.bin",
    ):
        squashfs.same(stock.at(name), again.at(name), name)
    assert not stray(data, after, given)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_no_free_inode_is_refused(data: bytes) -> None:
    image = ext4.Image(data)
    full = bytearray(data)
    for group in range(image.groups):
        desc = image.descriptor(group)
        if not ext4.word(desc, 0x12, 2) & ext4.INODE_UNINIT:
            at = ext4.word(desc, 4, 4) * image.size
            full[at : at + image.size] = bytes([0xFF]) * image.size
    tree = ext4.read(bytes(full))
    tree.put("new", b"new\n", like="tiny.txt")
    with pytest.raises(FatalError, match="no free inode left"):
        ext4.write(tree)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_the_copies_carry_the_new_counts_and_descriptors(data: bytes) -> None:
    image = ext4.Image(data)
    after = ext4.write(ready(data))
    assert ext4.word(after, 1024 + 0x0C, 4) < ext4.word(data, 1024 + 0x0C, 4)
    for group in image.backups:
        at = (image.first + group * image.per_group) * image.size
        assert after[at + 0x0C : at + 0x14] == after[1024 + 0x0C : 1024 + 0x14]
        table = after[at + image.size : at + image.size + 32 * image.groups]
        assert table == after[image.gdt : image.gdt + 32 * image.groups]
        assert table != data[at + image.size : at + image.size + 32 * image.groups]
    two = ext4.Image(after)
    for group in range(image.groups):
        assert ext4.word(two.descriptor(group), 0x1E, 2) == two.checksum(
            group, two.descriptor(group)
        )
    assert sum(
        ext4.word(two.descriptor(group), 0x0C, 2) for group in range(image.groups)
    ) == (ext4.word(after, 1024 + 0x0C, 4))


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_the_copies_lie_where_the_writer_puts_its_own(data: bytes) -> None:
    # Where mke2fs put the superblock's and the descriptor table's copies, at each
    # block size: the writer's own copies go to the same bytes.
    image = ext4.Image(data)
    assert image.backups == {1, 3, 5, 7}
    for start, length, extra in ((1024, 1024, 0), (image.gdt, 32 * image.groups, 1)):
        found, at = [], data.find(data[start : start + length])
        while at != -1:
            found.append(at)
            at = data.find(data[start : start + length], at + 1)
        assert sorted(found) == sorted([
            start,
            *(
                (image.first + group * image.per_group + extra) * image.size
                for group in image.backups
            ),
        ])


@pytest.mark.skipif(
    condition=sys.platform != "linux"
    or shutil.which("mke2fs") is None
    or shutil.which("unshare") is None,
    reason="the fixture script needs Linux's mke2fs and a root-mapped namespace",
)
def test_the_fixture_script_makes_images_that_read_as_the_committed_trees(
    tmp_path: pathlib.Path,
) -> None:
    empty = tmp_path / "tree"
    empty.mkdir()
    one, two = tmp_path / "one.ext4", tmp_path / "two.ext4"
    ran = subprocess.run(
        [
            shutil.which("unshare"),
            "--user",
            "--map-root-user",
            "--mount",
            FIXTURE,
            str(empty),
            str(one),
            str(two),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    if ran.returncode:
        pytest.skip(f"the fixture script did not run here: {ran.stderr.strip()[-300:]}")
    squashfs.same(ext4.read(one.read_bytes()), ext4.read(EXT4_REFERENCE))
    squashfs.same(ext4.read(two.read_bytes()), ext4.read(EXT4_STOCK_BLOCK_REFERENCE))


def test_the_groups_with_a_backup_are_the_ones_sparse_super_names() -> None:
    assert ext4.backed(8) == {1, 3, 5, 7}
    assert ext4.backed(30) == {1, 3, 5, 7, 9, 25, 27}
    assert ext4.runs([7, 8, 9, 20, 21]) == [(7, 3), (20, 2)]
    assert ext4.runs([]) == []


def test_the_reference_images_are_the_ones_the_fixture_script_made() -> None:
    assert (len(EXT4_REFERENCE), hashlib.sha256(EXT4_REFERENCE).hexdigest()) == (
        EXT4_SIZE,
        EXT4_SHA256,
    )
    assert (
        len(EXT4_STOCK_BLOCK_REFERENCE),
        hashlib.sha256(EXT4_STOCK_BLOCK_REFERENCE).hexdigest(),
    ) == (EXT4_STOCK_BLOCK_SIZE, EXT4_STOCK_BLOCK_SHA256)


@pytest.mark.parametrize("data", IMAGES.values(), ids=IMAGES)
def test_what_the_route_may_not_write_is_refused_before_anything_is(
    data: bytes,
) -> None:
    step = ext4.Image(data).size
    free = ext4.word(data, 1024 + 0x0C, 4)

    def overfull(tree: squashfs.Node) -> None:
        tree.put("labelled", b"x", like="tiny.txt")
        tree.at("labelled").xattrs = ((b"user.big", b"x" * 300),)

    def odd_name(tree: squashfs.Node) -> None:
        tree.at("empty").xattrs = ((b"weird.thing", b"x"),)

    cases = [
        (
            lambda tree: tree.put("too-big", bytes((free + 1) * step), like="tiny.txt"),
            "no room left",
        ),
        (
            lambda tree: tree.at("wide").children.pop(
                "name-of-a-file-that-is-long-001"
            ),
            "removes an entry",
        ),
        (
            lambda tree: tree.put("tiny.txt", b"changed\n", like="tiny.txt"),
            "hard-linked",
        ),
        (
            lambda tree: tree.put(
                "random.bin",
                tree.at("random.bin").content,
                label=b"u:object_r:system_file:s0",
                like="random.bin",
            ),
            "attributes lie in a block of their own",
        ),
        (
            lambda tree: tree.children.update(
                emptydir=squashfs.Node(squashfs.Kind.FILE, 0o644, 0, 0, 0, b"x")
            ),
            "another kind of node",
        ),
        (
            lambda tree: tree.children.update(
                new_link=squashfs.Node(
                    squashfs.Kind.SYMLINK, 0o777, 0, 0, 0, b"tiny.txt"
                )
            ),
            "neither a file nor a directory",
        ),
        (overfull, "do not fit in its inode"),
        (odd_name, "has no prefix ext4 keeps"),
    ]
    for change, message in cases:
        tree = ext4.read(data)
        change(tree)
        with pytest.raises(FatalError, match=message):
            ext4.write(tree)


def test_write_takes_only_a_tree_read_from_an_ext4_image() -> None:
    bare = squashfs.Node(squashfs.Kind.DIR, 0o755, 0, 0, 1)
    with pytest.raises(FatalError, match="was not read from an ext4 image"):
        ext4.write(bare)
    tree = ext4.read(EXT4_REFERENCE)
    tree.image = b""
    with pytest.raises(FatalError, match="was not read from an ext4 image"):
        ext4.write(tree)
