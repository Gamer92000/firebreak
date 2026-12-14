from __future__ import annotations

import dataclasses
import hashlib
import os
import shutil
import struct
import subprocess
from typing import TYPE_CHECKING

import pytest
from conftest import SQUASHFS_REFERENCE, SQUASHFS_SHA256, SQUASHFS_SIZE

from firebreak import squashfs
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

LABEL = (b"security.selinux", b"u:object_r:system_file:s0")
SHARED = (b"user.a", b"one")


@pytest.fixture
def reference() -> squashfs.Node:
    return squashfs.read(SQUASHFS_REFERENCE)


# A metadata block's body, expanded.
def body(block: bytes) -> bytes:
    raw = block[2 : csize(block)]
    return (
        raw
        if struct.unpack_from("<H", block)[0] & squashfs.COMPRESSED_META
        else (squashfs.inflate(raw))
    )


# A metadata block's size on disk, its two-byte header with.
def csize(block: bytes) -> int:
    return 2 + (struct.unpack_from("<H", block)[0] & (squashfs.COMPRESSED_META - 1))


# A file's node, 1000:2000 and mode 644, with what `changes` says.
def file(content: bytes, **changes: object) -> squashfs.Node:
    node = squashfs.Node(squashfs.Kind.FILE, 0o644, 1000, 2000, 1230768000, content)
    return dataclasses.replace(node, **changes) if changes else node


# A link's node, pointing at `target`.
def link(target: bytes, **changes: object) -> squashfs.Node:
    node = squashfs.Node(squashfs.Kind.SYMLINK, 0o777, 1000, 2000, 1230768000, target)
    return dataclasses.replace(node, **changes) if changes else node


def reading(inode: bytes) -> squashfs.Node:
    """Read the one inode `inode` stands for, in the fixture's image otherwise.

    Returns:
        The file's node.

    """
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    reader.inode_places = {0: 0}
    reader.inodes = inode
    return reader.node(0, 1)


# One long regular inode, as a reader is given it: number 1, root's, one block.
def reg(size: int, start: int, listed: int, fragment: int, offset: int) -> bytes:
    return (
        squashfs.BASE.pack(squashfs.FILE, 0o644, 0, 0, 1, 1)
        + squashfs.LREG.pack(start, size, 0, 1, fragment, offset, squashfs.NO_XATTR)
        + struct.pack("<I", listed)
    )


def round_trip(root: squashfs.Node) -> squashfs.Node:
    return squashfs.read(squashfs.write(root))


def test_a_block_list_that_ends_early_is_refused() -> None:
    # The inode says two blocks but holds one, a hole: nothing follows for the second.
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    reader.inode_places = {0: 0}
    reader.inodes = reg(2 * squashfs.BLOCK, 0, 0, squashfs.NO_FRAGMENT, 0)
    with pytest.raises(FatalError, match="a structure ends early"):
        reader.node(0, 1)


def test_a_block_that_expands_to_other_than_the_file_says_is_refused() -> None:
    stored_ = reg(100, 0, 16 | squashfs.COMPRESSED, squashfs.NO_FRAGMENT, 0)
    with pytest.raises(FatalError, match="a block is not its stated size"):
        reading(stored_)


def test_a_block_zstd_cannot_shrink_is_stored_as_it_is() -> None:
    noise = os.urandom(squashfs.BLOCK)
    assert squashfs.squeeze(noise) == (noise, squashfs.COMPRESSED)
    words = b"the same words again and again\n" * (squashfs.BLOCK // 29 + 1)
    packed, flag = squashfs.squeeze(words[: squashfs.BLOCK])
    assert flag == 0
    assert squashfs.inflate(packed) == words[: squashfs.BLOCK]
    writer = squashfs.Writer(file(noise))
    assert writer.placements[id(writer.order[0])].blocks == (
        squashfs.BLOCK | squashfs.COMPRESSED,
    )
    assert round_trip(file(noise)).content == noise


def test_a_cursor_stops_at_the_end_of_what_it_has() -> None:
    cursor = squashfs.Cursor(SQUASHFS_REFERENCE[:104], 8)
    assert cursor.take(squashfs.SUPER) == squashfs.SUPER.unpack_from(
        SQUASHFS_REFERENCE, 8
    )
    with pytest.raises(FatalError, match="a structure ends early"):
        cursor.take(squashfs.SUPER)
    with pytest.raises(FatalError, match="a structure ends early"):
        squashfs.Cursor(b"abc", 0).cut(4)
    assert squashfs.Cursor(b"abcd", 0).cut(4) == b"abcd"
    assert squashfs.place({0: 40}, 5) == 45
    with pytest.raises(FatalError, match="names a block that is not there"):
        squashfs.place({0: 40}, 1 << 16)


def test_a_damaged_image_is_named_where_it_is_damaged() -> None:
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    with pytest.raises(FatalError, match="an owner is not in the id table"):
        reader.id(99)
    with pytest.raises(FatalError, match="no such fragment"):
        reader.fragment(50)
    with pytest.raises(FatalError, match="no such xattr id"):
        reader.attributes(99)
    with pytest.raises(FatalError, match="a block does not decompress"):
        squashfs.inflate(b"not zstd")
    with pytest.raises(FatalError, match="an entry points at another inode"):
        reader.node(reader.root, 99)
    with pytest.raises(FatalError, match="names a block that is not there"):
        reader.node(1 << 20)
    head = squashfs.superblock(SQUASHFS_REFERENCE)

    def patched(at: int, what: bytes) -> bytes:
        damaged = bytearray(SQUASHFS_REFERENCE)
        damaged[at : at + len(what)] = what
        return bytes(damaged)

    # An index that runs past the image, and a block whose header would be cut off.
    with pytest.raises(FatalError, match="an index ends early"):
        squashfs.Reader(SQUASHFS_REFERENCE[: head.id_table + 4])
    with pytest.raises(FatalError, match="a block ends early"):
        squashfs.Reader(
            patched(head.id_table, struct.pack("<Q", len(SQUASHFS_REFERENCE) - 1))
        )
    # A fragment whose data the image ends before.
    fragments = struct.unpack_from("<Q", SQUASHFS_REFERENCE, head.fragment_table)[0]
    with pytest.raises(FatalError, match="the data ends early"):
        squashfs.read(
            patched(fragments + 2, struct.pack("<Q", len(SQUASHFS_REFERENCE) - 4))
        )
    # A directory table made to start inside another table's block.
    with pytest.raises(FatalError, match="damaged"):
        squashfs.read(patched(80, struct.pack("<Q", head.inode_table + 100)))


def test_a_device_number_round_trips_both_ways() -> None:
    assert squashfs.device_major_minor(0x501, long=False) == (5, 1)
    assert squashfs.device_number(5, 300) == 0x10052C
    assert squashfs.device_major_minor(0x10052C, long=True) == (5, 300)
    assert squashfs.device_major_minor(0x10052C, long=False) == (5, 44)


def test_a_directory_header_holds_256_entries() -> None:
    root = squashfs.Node(squashfs.Kind.DIR, 0o755, 0, 0, 1)
    for index in range(600):
        root.children[f"f{index:03}"] = file(b"x")
    squashfs.same(root, round_trip(root))
    entries = squashfs.Writer(root).directory(root, [0] * 601)
    headers, at = [], 0
    while at < len(entries):
        count = struct.unpack_from("<I", entries, at)[0]
        headers.append(count + 1)
        at += 12
        for _ in range(count + 1):
            at += 8 + struct.unpack_from("<H", entries, at + 6)[0] + 1
    assert (headers, at) == ([256, 256, 88], len(entries))


def test_a_directory_header_with_too_many_entries_is_refused() -> None:
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    reader.held.clear()
    # A root directory at the start of a directory table holding one too-full header.
    reader.inode_places = {0: 0}
    reader.inodes = squashfs.BASE.pack(
        squashfs.Kind.DIR + squashfs.LONG, 0o40755, 0, 0, 1, 1
    ) + squashfs.LDIR.pack(2, 15, 0, 1, 0, 0, squashfs.NO_XATTR)
    reader.directory_places = {0: 0}
    reader.directories = squashfs.DIR_HEADER.pack(256, 0, 1)
    with pytest.raises(FatalError, match="too many entries under a header"):
        reader.node(0, 1)


def test_a_file_is_not_put_where_a_file_is_nor_like_one_that_is_not_there() -> None:
    root = tree()
    with pytest.raises(FatalError, match="small/inside is not in a directory"):
        root.put("small/inside", b"x", like="small")
    with pytest.raises(FatalError, match="the image has no nowhere"):
        root.put("x", b"x", like="nowhere")


def test_a_hole_is_a_block_of_zeros_and_a_stored_block_is_taken_as_it_is() -> None:
    hole = reg(squashfs.BLOCK, 0, 0, squashfs.NO_FRAGMENT, 0)
    assert reading(hole).content == bytes(squashfs.BLOCK)
    # The image's first 16 bytes, stored as they are, as a file's one block.
    stored_ = reg(16, 0, 16 | squashfs.COMPRESSED, squashfs.NO_FRAGMENT, 0)
    assert reading(stored_).content == SQUASHFS_REFERENCE[:16]
    # exact.txt's one block, 21 bytes of zstd in the fixture, for its 128 KB of x.
    assert reading(reg(squashfs.BLOCK, 298, 0x15, squashfs.NO_FRAGMENT, 0)).content == (
        b"x" * squashfs.BLOCK
    )


def test_a_node_of_no_kind_is_not_written() -> None:
    root = tree()
    odd = squashfs.Node(99, 0o644, 0, 0, 1, b"x")  # type: ignore[arg-type]
    root.children["odd"] = odd
    with pytest.raises(FatalError, match="a node of this kind is not written"):
        squashfs.Writer(root).inode(odd)


def test_a_table_is_blocks_with_their_index_after_them() -> None:
    data = bytes(range(256)) * 40  # 10240 bytes: two blocks
    table, index = squashfs.indexed(data, 500)
    first, second = struct.unpack_from("<2Q", table, index)
    assert (first, second) == (500, 500 + csize(table))
    assert body(table) == data[:8192]
    assert body(table[csize(table) : index]) == data[8192:]
    assert len(table) - index == 16
    assert squashfs.indexed(b"", 500) == (b"", 0)
    assert squashfs.kept(b"abc") == b"\x03\x80abc"
    assert body(squashfs.block(b"a" * 8192)) == b"a" * 8192
    assert len(squashfs.block(b"a" * 8192)) < 100


def test_a_tail_end_its_fragment_lacks_is_refused() -> None:
    # random.bin lies at 1211 in the fixture's one fragment, 4096 bytes of it.
    assert len(reading(reg(4096, 0, 0, 0, 1211)).content) == 4096
    with pytest.raises(FatalError, match="a file is not its stated size"):
        reading(reg(9000, 0, 0, 0, 1211))


def test_a_tree_is_walked_in_order_with_its_links_and_parents() -> None:
    shared = file(b"s")
    root = tree()
    root.children |= {"one": shared, "two": shared}
    found = squashfs.walk(root)
    assert [node.kind for node in found.order] == [
        squashfs.Kind.DIR,
        squashfs.Kind.FILE,
        squashfs.Kind.SYMLINK,
        squashfs.Kind.FILE,
        squashfs.Kind.FILE,
        squashfs.Kind.FILE,
    ]
    assert found.numbers[id(shared)] == 4
    assert found.links[id(shared)] == 2
    assert found.links[id(root)] == 1
    assert found.parents[id(shared)] == 1
    again = round_trip(root)
    assert again.at("one") is again.at("two")


def test_a_tree_of_every_kind_round_trips() -> None:
    root = tree()
    root.children |= {
        "block": squashfs.Node(squashfs.Kind.BLOCK, 0o600, 0, 0, 7, major=1, minor=5),
        "char": squashfs.Node(squashfs.Kind.CHAR, 0o600, 0, 0, 7, major=5, minor=1),
        "fifo": squashfs.Node(squashfs.Kind.FIFO, 0o600, 0, 0, 7),
        "labelled": link(b"empty", xattrs=(LABEL,)),
        # A short device inode keeps eight bits of each number, as the kernel decodes
        # it; a long one, with an xattr, keeps twelve and twenty.
        "socket": squashfs.Node(
            squashfs.Kind.SOCKET, 0o600, 0, 0, 7, major=600, minor=300, xattrs=(SHARED,)
        ),
    }
    again = round_trip(root)
    squashfs.same(root, again)
    assert again.at("fifo").kind is squashfs.Kind.FIFO
    assert (again.at("char").major, again.at("char").minor) == (5, 1)
    assert (again.at("socket").major, again.at("socket").minor) == (600, 300)
    assert again.at("socket").xattrs == (SHARED,)
    assert again.at("labelled").xattrs == (LABEL,)
    again.children["char"] = dataclasses.replace(again.at("char"), minor=8)
    with pytest.raises(FatalError, match="/char differs in minor"):
        squashfs.same(root, again)


def test_an_empty_directory_is_three_bytes() -> None:
    empty = squashfs.Node(squashfs.Kind.DIR, 0o755, 0, 0, 1)
    root = squashfs.Node(squashfs.Kind.DIR, 0o755, 0, 0, 1, children={"d": empty})
    assert round_trip(root).at("d").children == {}
    writer = squashfs.Writer(root)
    writer.image()
    assert writer.directory(empty, [0]) == b""
    assert writer.placements[id(empty)].entries == 3


def test_an_image_ends_on_a_4_kib_boundary_like_one_mksquashfs_pads() -> None:
    # A block device holds whole 512-byte sectors only, and the kernel mounts nothing
    # whose last byte the device cuts off: unpadded, this image was refused on a Dot
    # (2026-12-01), and mounted once padded.
    image = squashfs.write(tree())
    head = squashfs.superblock(image)
    assert len(image) % squashfs.PAD == 0
    assert head.used < len(image)  # the image's own bytes end short of a boundary
    assert head.used % 512  # a block device would cut the last of them off
    stock = squashfs.superblock(SQUASHFS_REFERENCE)
    assert len(SQUASHFS_REFERENCE) % squashfs.PAD == 0
    assert stock.used < len(SQUASHFS_REFERENCE)


def test_an_image_without_xattrs_names_no_xattr_table() -> None:
    bare = squashfs.Node(squashfs.Kind.DIR, 0o755, 0, 0, 1, children={"f": file(b"f")})
    image = squashfs.write(bare)
    assert squashfs.superblock(image).xattr_table == squashfs.NONE
    assert squashfs.read(image).at("f").content == b"f"


def test_an_inode_of_no_known_type_is_refused() -> None:
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    reader.inode_places = {0: 0}
    reader.inodes = squashfs.BASE.pack(99, 0o644, 0, 0, 1, 1)
    with pytest.raises(FatalError, match="an unknown inode type"):
        reader.node(0)


def test_an_xattr_the_format_has_no_namespace_for_is_refused() -> None:
    root = tree()
    root.children["odd"] = file(b"x", xattrs=((b"no.prefix", b"v"),))
    with pytest.raises(FatalError, match="no namespace SquashFS has"):
        squashfs.write(root)
    reader = squashfs.Reader(SQUASHFS_REFERENCE)
    reader.xattr_places = {0: 0}
    reader.xattr_data = struct.pack("<HH", 9, 1) + b"a" + struct.pack("<I", 1) + b"v"
    reader.xattr_ids = squashfs.XATTR.pack(0, 1, 4)
    with pytest.raises(FatalError, match="no namespace SquashFS has"):
        reader.attributes(0)


def test_at_names_what_is_there_and_refuses_what_is_not() -> None:
    root = round_trip(tree())
    assert root.at("small").content == b"small"
    with pytest.raises(FatalError, match="the image has no elsewhere"):
        root.at("elsewhere")
    with pytest.raises(FatalError, match="the image has no small/below"):
        root.at("small/below")


def test_inodes_are_packed_whole_and_directory_entries_may_straddle() -> None:
    blocks, references = squashfs.pack([b"a" * 8190, b"b" * 10])
    assert references == [0, csize(blocks) << 16]
    assert (body(blocks), body(blocks[csize(blocks) :])) == (b"a" * 8190, b"b" * 10)
    with pytest.raises(FatalError, match="too large for SquashFS"):
        squashfs.pack([b"x" * (squashfs.METADATA + 1)])
    assert squashfs.pack([]) == (b"\x00\x80", [])
    references, table = squashfs.stream([b"a" * 8190, b"b" * 10])
    assert references == [0, 8190]
    assert body(table) == b"a" * 8190 + b"bb"
    assert body(table[csize(table) :]) == b"b" * 8
    assert squashfs.stored(b"abcd") == b"\x04\x80abcd"


def test_only_a_zstd_squashfs_4_in_128k_blocks_is_read() -> None:
    for at, what, said in (
        (0, b"nope", "not a SquashFS 4.0 image"),
        (28, struct.pack("<HH", 3, 0), "not a SquashFS 4.0 image"),
        (20, struct.pack("<H", 1), "only zstd in 128 KB blocks"),
        (12, struct.pack("<I", 65536), "only zstd in 128 KB blocks"),
    ):
        damaged = bytearray(SQUASHFS_REFERENCE)
        damaged[at : at + len(what)] = what
        with pytest.raises(FatalError, match=said):
            squashfs.read(bytes(damaged))
    with pytest.raises(FatalError, match="no superblock"):
        squashfs.read(SQUASHFS_REFERENCE[:95])
    head = squashfs.superblock(SQUASHFS_REFERENCE)
    assert (head.inodes, head.fragments, head.ids) == (712, 1, 1)
    assert head.inode_table < head.directory_table < head.fragment_table
    assert head.fragment_table < head.id_table < head.xattr_table


def test_put_gives_a_file_the_label_asked_for_and_keeps_its_model_s_other_xattrs() -> (
    None
):
    root = tree()
    root.children["model"] = file(b"m", xattrs=(SHARED, LABEL))
    root.children["bare"] = file(b"b")
    keys = b"u:object_r:adb_keys_file:s0"
    root.put("relabelled", b"r", label=keys, like="model")
    root.put("labelled", b"l", label=keys, like="bare")
    again = round_trip(root)
    assert again.at("relabelled").xattrs == (SHARED, (squashfs.SELINUX, keys))
    assert again.at("labelled").xattrs == ((squashfs.SELINUX, keys),)
    assert again.at("model").xattrs == (SHARED, LABEL)


def test_put_replaces_a_file_keeping_what_it_looks_like_and_adds_like_a_model() -> None:
    root = tree()
    small = root.at("small")
    root.put("small", b"other", like="small")
    root.put("new", b"made", like="link")
    again = round_trip(root)
    assert again.at("small").content == b"other"
    assert again.at("small").xattrs == small.xattrs
    assert again.at("small").mtime == small.mtime
    new = again.at("new")
    assert (new.content, new.mode, new.kind) == (b"made", 0o777, squashfs.Kind.FILE)


def test_same_names_the_first_node_that_differs() -> None:
    one = round_trip(tree())
    for changes in (
        {"mode": 0o600},
        {"uid": 1},
        {"gid": 1},
        {"mtime": 2},
        {"content": b"other"},
        {"xattrs": (SHARED,)},
    ):
        other = round_trip(tree())
        other.children["small"] = dataclasses.replace(other.at("small"), **changes)
        said = "its xattrs" if "xattrs" in changes else next(iter(changes))
        with pytest.raises(FatalError, match=f"/small differs in {said}"):
            squashfs.same(one, other)
    other = round_trip(tree())
    del other.children["link"]
    with pytest.raises(FatalError, match="holds other entries"):
        squashfs.same(one, other)
    other = round_trip(tree())
    other.children["small"] = squashfs.Node(squashfs.Kind.FIFO, 0o644, 0, 0, 1)
    with pytest.raises(FatalError, match="/small differs in kind"):
        squashfs.same(one, other)


def test_small_files_fill_one_fragment_then_the_next() -> None:
    chunk = b"s" * 60000
    root = squashfs.Node(
        squashfs.Kind.DIR,
        0o755,
        0,
        0,
        1,
        children={"a": file(chunk), "b": file(chunk), "c": file(chunk)},
    )
    writer = squashfs.Writer(root)
    assert len(writer.fragments) == 2
    assert writer.placements[id(root.at("c"))].tail[0] == 1
    squashfs.same(root, round_trip(root))


def test_small_files_share_a_fragment_and_a_whole_block_takes_its_own() -> None:
    root = tree()
    writer = squashfs.Writer(root)
    small = writer.placements[id(root.at("small"))]
    whole = writer.placements[id(root.at("whole"))]
    assert (small.blocks, small.cut, small.tail) == ((), 0, (0, 0))
    assert (whole.cut, whole.tail) == (1, (squashfs.NO_FRAGMENT, 0))
    assert len(writer.fragments) == 1
    assert whole.blocks[0] & squashfs.COMPRESSED == 0  # one word, over and over
    assert writer.placements[id(root.at("empty"))].blocks == ()
    assert round_trip(root).at("whole").content == b"w" * squashfs.BLOCK


def test_the_first_xattr_list_of_an_image_starts_at_its_data_s_first_byte() -> None:
    labels = ((b"user.one", b"1"), (b"user.two", b"2"))
    root = squashfs.Node(
        squashfs.Kind.DIR, 0o755, 0, 0, 1, children={"f": file(b"f", xattrs=labels)}
    )
    assert squashfs.xattrs(squashfs.walk(root).order)[2] == [(0, 2, 20)]
    assert round_trip(root).at("f").xattrs == labels


def test_the_fixture_is_the_reference_writer_s() -> None:
    assert (
        len(SQUASHFS_REFERENCE),
        hashlib.sha256(SQUASHFS_REFERENCE).hexdigest(),
    ) == (SQUASHFS_SIZE, SQUASHFS_SHA256)


@pytest.mark.skipif(shutil.which("unsquashfs") is None, reason="no unsquashfs here")
def test_the_reference_tool_describes_what_is_written_as_its_own(
    reference: squashfs.Node, tmp_path: pathlib.Path
) -> None:
    mine, theirs = tmp_path / "mine.sqfs", tmp_path / "theirs.sqfs"
    mine.write_bytes(squashfs.write(reference))
    theirs.write_bytes(SQUASHFS_REFERENCE)

    def described(image: pathlib.Path) -> bytes:
        return subprocess.run(
            ["unsquashfs", "-no-progress", "-pf", "-", str(image)],
            capture_output=True,
            check=True,
        ).stdout

    assert described(mine) == described(theirs)


def test_the_superblock_is_written_over_the_data_and_the_compression_options() -> None:
    image = squashfs.write(tree())
    head = squashfs.superblock(image)
    assert (head.inodes, head.fragments, head.ids) == (5, 1, 3)
    assert head.root >> 16 > 0  # the root, a directory, is written after the others
    # The xattr table ends the image's own bytes: its header, then the index of its
    # one block; zeros to a 4 KiB boundary follow.
    assert head.xattr_table == head.used - 24
    assert head.used <= len(image) <= head.used + squashfs.PAD - 1
    assert image[head.used :] == bytes(len(image) - head.used)
    assert struct.unpack_from("<HI", image, 96) == (0x8004, squashfs.LEVEL)
    assert squashfs.read(image).at("whole").content == b"w" * squashfs.BLOCK
    assert len(squashfs.write(tree())) == len(image)


def test_what_is_read_is_written_and_read_again_the_same(
    reference: squashfs.Node,
) -> None:
    again = round_trip(reference)
    squashfs.same(reference, again)
    assert again.at("hard") is again.at("tiny.txt")
    assert len(squashfs.write(reference)) <= len(SQUASHFS_REFERENCE)


def test_what_the_reference_wrote_is_read_whole(reference: squashfs.Node) -> None:
    assert sorted(reference.children) == [
        "big.txt",
        "dir",
        "empty",
        "emptydir",
        "exact.txt",
        "fifo",
        "hard",
        "labelled",
        "link",
        "random.bin",
        "tiny.txt",
        "wide",
    ]
    tiny = reference.at("tiny.txt")
    assert (tiny.content, tiny.mode, tiny.uid, tiny.gid) == (b"tiny\n", 0o644, 0, 0)
    # A hard link is one inode, met twice; a short inode's start is in bytes.
    assert reference.at("hard") is tiny
    assert reference.at("link").kind is squashfs.Kind.SYMLINK
    assert reference.at("link").content == b"tiny.txt"
    assert reference.at("fifo").kind is squashfs.Kind.FIFO
    assert reference.at("empty").content == b""
    assert reference.at("emptydir").children == {}
    assert reference.at("exact.txt").content == b"x" * squashfs.BLOCK
    assert len(reference.at("big.txt").content) == 308000
    assert len(reference.at("dir").children) == 300
    assert len(reference.at("wide").children) == 400  # entries long enough for an index
    assert sorted(tiny.xattrs) == sorted([LABEL, SHARED])
    # A value 200 bytes long lies out of line; one two files share does too.
    random = dict(reference.at("random.bin").xattrs)
    assert random[b"user.big"] == b"b" * 200
    assert random[b"user.a"] == b"one"
    assert reference.at("dir").xattrs == (LABEL,)


def test_xattrs_fill_one_block_then_the_next() -> None:
    labels = tuple((b"user.%d" % index, b"v" * 60) for index in range(140))
    root = squashfs.Node(
        squashfs.Kind.DIR, 0o755, 0, 0, 1, children={"f": file(b"f", xattrs=labels)}
    )
    squashfs.same(root, round_trip(root))


# A tree: a file a block long, a small labelled one, an empty one and a link.
def tree() -> squashfs.Node:
    return squashfs.Node(
        squashfs.Kind.DIR,
        0o755,
        0,
        0,
        1,
        children={
            "empty": file(b""),
            "link": link(b"small"),
            "small": file(b"small", xattrs=(LABEL,)),
            "whole": file(b"w" * squashfs.BLOCK),
        },
    )
