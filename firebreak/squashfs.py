"""SquashFS 4.0 read and written in Python, with zstd.

This is what makes a Cannoli Echo's rooted system image out of the stock one in its
OTA, on the computer: the Echo cannot make it itself, its data partition being 179 MiB,
too small to unpack an image on. What is written has the layout mksquashfs gives: 128 KB
blocks compressed one by one, files smaller than that packed into fragments, and the
inodes, the directories, the ids and the xattrs each in compressed metadata blocks.
"""

from __future__ import annotations

import dataclasses
import enum
import os
import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import starmap

import zstandard

from firebreak.ui import FatalError

BASE = struct.Struct("<HHHHII")  # every inode: type, mode, uid, gid, mtime, number
BLOCK = 1 << 17
BLOCK_LOG = 17
COMPRESSED = 1 << 24  # a data block's or a fragment's size: set when stored as it is
COMPRESSED_META = 1 << 15  # a metadata block's header: the same, for its kind of block
COMPRESSOR = 6  # zstd, the only one read or written
DAMAGED = "the SquashFS image is damaged: "
DEVICE = struct.Struct("<II")  # devices, pipes and sockets: nlink, the device number
DEVICES = frozenset({
    4,
    5,
    6,
    7,
    11,
    12,
    13,
    14,
})  # devices, pipes, sockets: short, long
DIR = struct.Struct("<IIHHI")
DIRECTORIES = 8192 // (BASE.size + 24)  # directory inodes in one stored metadata block
DIR_ENTRY = struct.Struct("<HhHH")  # where, which inode, the node's kind, the name size
DIR_HEADER = struct.Struct("<III")  # entries less one, inode block, first inode number
DIR_INDEX = struct.Struct("<III")  # a long directory's index: place, block, name size
EMPTY = 3  # what every directory's size counts beyond its entries; an empty one's all
ENTRIES = 256  # at most under one directory header
FILE = 9  # the long regular inode, the one written: a byte offset and an xattr
FRAGMENT = struct.Struct("<QII")
LDIR = struct.Struct("<IIIIHHI")  # nlink, size, start, parent, indexes, offset, xattr
LEVEL = 19
LISTED = struct.Struct("<I")  # one block of a file, in its inode: stored size and flag
LOCAL = threading.local()
LONG = 7  # added to a short inode type for the long one, which carries an xattr
LREG = struct.Struct("<QqQIIII")  # start, size, holes, nlink, fragment, offset, xattr
MAGIC = 0x73717368
METADATA = 8192
MKFS_TIME = 1793065440  # the OS builder's, so images of one tree compare
NONE = 0xFFFFFFFFFFFFFFFF
NO_FRAGMENT = 0xFFFFFFFF
NO_XATTR = 0xFFFFFFFF
OPTIONS = 1 << 10  # the flag: compression options follow the superblock
OUT_OF_LINE = 256  # an xattr whose value lies elsewhere in the table
# mksquashfs pads an image to this many bytes, and the kernel needs it: a block device
# holds whole 512-byte sectors only, and mounts nothing whose last byte the device cuts
# off. An image of 351,272 bytes was refused as invalid on a Dot until it was padded.
PAD = 4096
PREFIXES = (b"user.", b"trusted.", b"security.")
REFERENCE = struct.Struct("<Q")  # where an out-of-line xattr value lies
REG = struct.Struct("<IIII")
SELINUX = b"security.selinux"  # the xattr that holds a node's label
SHORT = 32767  # how far from its first inode a directory header's entries reach
STORED = 2 + METADATA  # what a full metadata block stored as it is takes in the image
SUPER = struct.Struct("<IIIIIHHHHHHQQQQQQQQ")
SYMLINK = struct.Struct("<II")
XATTR = struct.Struct("<QII")  # an id: where, how many entries, what stat would tell
XATTR_ENTRY = struct.Struct("<HH")  # the prefix, the name size less the prefix
XATTR_TABLE = struct.Struct("<QII")  # the data's place, the ids, nothing


XATTR_VAL = struct.Struct("<I")


List = tuple[tuple[bytes, bytes], ...]  # one node's xattrs, each with its whole name


class Cursor:
    """A place in an expanded table, from which structures are taken in turn."""

    def __init__(self, data: bytes, at: int) -> None:
        self.data = data
        self.at = at

    def cut(self, size: int) -> bytes:
        """Take `size` bytes and move past them.

        Returns:
            The bytes taken.

        Raises:
            FatalError: When the table ends first.

        """
        end = self.at + size
        if end > len(self.data):
            raise FatalError(message=DAMAGED + "a structure ends early")
        self.at = end
        return self.data[self.at - size : end]

    def take(self, layout: struct.Struct) -> tuple:
        """Take what `layout` describes and move past it.

        Returns:
            What `layout` describes, as `unpack_from` gives it.

        Raises:
            FatalError: When the table ends first.

        """
        end = self.at + layout.size
        if end > len(self.data):
            raise FatalError(message=DAMAGED + "a structure ends early")
        self.at = end
        return layout.unpack_from(self.data, end - layout.size)


class Kind(enum.IntEnum):
    """A node's kind, by SquashFS's short inode type."""

    BLOCK = 4
    CHAR = 5
    DIR = 1
    FILE = 2
    FIFO = 6
    SOCKET = 7
    SYMLINK = 3


KIND_OF = {kind + LONG: kind for kind in Kind}  # the long inode types, by kind


@dataclasses.dataclass
class Node:
    """One file, directory, link or device of the image, with all SquashFS keeps.

    Keeps of it: its kind, mode, owner, time, bytes, device numbers, xattrs and, for a
    directory, its children by name.
    """

    kind: Kind
    mode: int
    uid: int
    gid: int
    mtime: int
    content: bytes = b""  # a file's bytes, a link's target
    major: int = 0
    minor: int = 0
    xattrs: List = ()
    children: dict[str, Node] = dataclasses.field(default_factory=dict)

    def at(self, path: str) -> Node:
        """Return the node at `path`, below this one through its directories.

        Returns:
            The node at `path`.

        Raises:
            FatalError: When no such node is there.

        """
        found = self
        for part in path.split("/"):
            if found.kind is not Kind.DIR or part not in found.children:
                raise FatalError(message="the image has no " + path)
            found = found.children[part]
        return found

    def put(
        self, path: str, content: bytes, *, label: bytes | None = None, like: str
    ) -> None:
        """Add a file at `path`, or replace what is there, looking like the node `like`.

        Where `label` is given, the file takes it as its SELinux label in place of the
        label of `like`.

        Raises:
            FatalError: When `like` is not in the tree, or `path` not in a directory.

        """
        model = self.at(like)
        holder, _, name = path.rpartition("/")
        directory = self.at(holder) if holder else self
        if directory.kind is not Kind.DIR:
            raise FatalError(message=path + " is not in a directory")
        directory.children[name] = Node(
            Kind.FILE,
            model.mode,
            model.uid,
            model.gid,
            model.mtime,
            content,
            xattrs=model.xattrs if label is None else relabeled(model.xattrs, label),
        )


@dataclasses.dataclass
class Placement:
    """Where the writer put a node.

    For a file, its blocks and its tail end; for a directory, its entries.
    """

    raw: int = 0  # a file's first block among all the blocks, before they are written
    cut: int = 0  # how many blocks were cut from the file; a fragment's file has none
    start: int = 0  # a file's blocks in the image, a directory's entries' reference
    blocks: tuple[int, ...] = ()  # each block's stored size, with its flag
    tail: tuple[int, int] = (NO_FRAGMENT, 0)  # the fragment's index, the offset in it
    entries: int = EMPTY  # what the directory's size says: its entries and three bytes


class Reader:
    """A SquashFS image in memory, read from as its tree is walked."""

    @staticmethod
    def _device(cursor: Cursor, kind: int, owner: dict) -> tuple[Node, int]:
        """Read a device, pipe or socket inode at the cursor.

        Returns:
            The node and its xattr id.

        """
        _, device = cursor.take(DEVICE)
        major, minor = device_major_minor(device, long=kind in KIND_OF)
        node = Node(Kind(KIND_OF.get(kind, kind)), major=major, minor=minor, **owner)
        return node, cursor.take(XATTR_VAL)[0] if kind in KIND_OF else NO_XATTR

    @staticmethod
    def _symlink(cursor: Cursor, kind: int, owner: dict) -> tuple[Node, int]:
        """Read a symlink inode at the cursor.

        Returns:
            The link's node and its xattr id.

        """
        _, size = cursor.take(SYMLINK)
        target = cursor.cut(size)
        xattr = cursor.take(XATTR_VAL)[0] if kind != Kind.SYMLINK else NO_XATTR
        return Node(Kind.SYMLINK, content=target, **owner), xattr

    def __init__(self, data: bytes) -> None:
        self.data = data
        head = superblock(data)
        self.fragment_count = head.fragments
        self.root = head.root
        self.held: dict[
            int, Node
        ] = {}  # by an inode's reference: an inode met twice is one
        self.expanded: dict[int, bytes] = {}  # blocks, by where they are written
        self.ids = self._indexed(head.id_table, head.ids, 4)
        self.inode_places, self.inodes = self._stream(
            head.inode_table, head.directory_table
        )
        self.directory_places, self.directories = self._stream(
            head.directory_table, head.fragment_table
        )
        self.fragments = self._indexed(
            head.fragment_table, self.fragment_count, FRAGMENT.size
        )
        self.xattr_places: dict[int, int] = {}
        self.xattr_data = b""
        self.xattr_ids = b""
        if head.xattr_table != NONE:
            self._read_xattrs(head.xattr_table)

    def _block_of(self, start: int, entry: int, length: int) -> bytes:
        """Expand the data block at `start` whose stored size and flag `entry` is.

        Returns:
            The block's bytes expanded, or zeros for a hole.

        Raises:
            FatalError: When it ends early, does not decompress or has another size.

        """
        if entry == 0:  # a hole
            return bytes(length)
        raw = self._cut(start, entry & (COMPRESSED - 1))
        found = raw if entry & COMPRESSED else inflate(raw)
        if len(found) != length:
            raise FatalError(message=DAMAGED + "a block is not its stated size")
        return found

    def _children(self, start: int, size: int, offset: int) -> dict[str, Node]:
        """Read a directory's entries: names with the nodes they point at.

        Returns:
            The entries' names with the nodes they point at.

        Raises:
            FatalError: When they end early or hold too many under a header.

        """
        if size == EMPTY:
            return {}
        at = place(self.directory_places, (start << 16) | offset)
        entries = Cursor(self.directories, at)
        end = at + size - EMPTY
        found = {}
        while entries.at + DIR_HEADER.size <= end:
            count, where, first = entries.take(DIR_HEADER)
            if count >= ENTRIES:
                raise FatalError(message=DAMAGED + "too many entries under a header")
            for _ in range(count + 1):
                within, number, _, length = entries.take(DIR_ENTRY)
                name = entries.cut(length + 1)
                found[os.fsdecode(name)] = self.node(
                    (where << 16) | within, number + first
                )
        return found

    def _content(
        self, cursor: Cursor, size: int, fragment: int, offset: int, start: int
    ) -> bytes:
        """Read a file's bytes: its blocks, then its tail end from its fragment.

        Returns:
            The file's bytes.

        Raises:
            FatalError: When they are not the file's stated size.

        """
        out = bytearray()
        left = size
        count = size // BLOCK if fragment != NO_FRAGMENT else -(-size // BLOCK)
        for _ in range(count):
            entry = cursor.take(LISTED)[0]
            length = min(BLOCK, left)
            out += self._block_of(start, entry, length)
            start += entry & (COMPRESSED - 1)
            left -= length
        if fragment != NO_FRAGMENT:
            out += self.fragment(fragment)[offset : offset + left]
        if len(out) != size:
            raise FatalError(message=DAMAGED + "a file is not its stated size")
        return bytes(out)

    def _cut(self, start: int, size: int) -> bytes:
        """Take `size` bytes of the image at `start`.

        Returns:
            The bytes taken.

        Raises:
            FatalError: When the image ends first.

        """
        found = self.data[start : start + size]
        if len(found) != size:
            raise FatalError(message=DAMAGED + "the data ends early")
        return found

    def _directory(
        self, cursor: Cursor, kind: int, reference: int, owner: dict
    ) -> Node:
        """Read a directory inode at the cursor, with everything below it.

        Returns:
            The directory's node, with everything below it; a FatalError when its
            entries, or those below it, cannot be read.

        """
        if kind == Kind.DIR:
            start, _, size, offset, _ = cursor.take(DIR)
            xattr = NO_XATTR
        else:
            _, size, start, _, count, offset, xattr = cursor.take(LDIR)
            for _ in range(count):  # the index only tells where names are, for lookups
                _, _, length = cursor.take(DIR_INDEX)
                cursor.cut(length + 1)
        node = Node(Kind.DIR, **owner)
        self.held[reference] = node
        node.children = self._children(start, size, offset)
        return self._labelled(node, xattr, reference)

    def _expanded_at(self, offset: int) -> bytes:
        """Expand the metadata block written at `offset`.

        Returns:
            The block's bytes expanded.

        Raises:
            FatalError: When it ends early or does not decompress.

        """
        if offset not in self.expanded:
            if offset + 2 > len(self.data):
                raise FatalError(message=DAMAGED + "a block ends early")
            header = struct.unpack_from("<H", self.data, offset)[0]
            raw = self._cut(offset + 2, header & (COMPRESSED_META - 1))
            self.expanded[offset] = raw if header & COMPRESSED_META else inflate(raw)
        return self.expanded[offset]

    def _file(self, cursor: Cursor, kind: int, owner: dict) -> tuple[Node, int]:
        """Read a regular inode at the cursor.

        Returns:
            The file's node and its xattr id.

        """
        if kind == Kind.FILE:
            start, fragment, offset, size = cursor.take(REG)
            xattr = NO_XATTR
        else:
            start, size, _, _, fragment, offset, xattr = cursor.take(LREG)
        content = self._content(cursor, size, fragment, offset, start)
        return Node(Kind.FILE, content=content, **owner), xattr

    def _indexed(self, index: int, count: int, entry: int) -> bytes:
        """Expand what a table holds: its metadata blocks, by the index at `index`.

        Returns:
            The table's contents expanded and joined; a FatalError when the index
            ends early.

        """
        return b"".join(
            self._expanded_at(offset)
            for offset in self._indexed_offsets(index, count, entry)
        )

    def _indexed_offsets(self, index: int, count: int, entry: int) -> tuple[int, ...]:
        """Tell where the metadata blocks of a table are written, by its index.

        Returns:
            Where each of its metadata blocks is written in the image.

        Raises:
            FatalError: When the index ends early.

        """
        blocks = -(-count * entry // METADATA)
        if index + blocks * 8 > len(self.data):
            raise FatalError(message=DAMAGED + "an index ends early")
        return struct.unpack_from(f"<{blocks}Q", self.data, index)

    def _labelled(self, node: Node, xattr: int, reference: int) -> Node:
        """Give a node its xattrs, and remember it by its reference.

        Returns:
            The node, remembered.

        """
        if xattr != NO_XATTR:
            node.xattrs = self.attributes(xattr)
        self.held[reference] = node
        return node

    def _read_xattrs(self, at: int) -> None:
        """Read the xattr data and the ids into it, which the table at `at` names."""
        data_at, count, _ = XATTR_TABLE.unpack_from(self.data, at)
        offsets = self._indexed_offsets(at + XATTR_TABLE.size, count, XATTR.size)
        # The data's blocks end where the ids' first block begins.
        self.xattr_places, self.xattr_data = self._stream(data_at, offsets[0])
        self.xattr_ids = b"".join(self._expanded_at(offset) for offset in offsets)

    def _stream(self, start: int, end: int) -> tuple[dict[int, int], bytes]:
        """Expand every metadata block from `start` to `end`.

        Returns:
            Each block's place in what is joined, by where it is written relative to
            `start`, and what is joined.

        """
        out = []
        places = {}
        first = start
        while start < end:
            places[start - first] = sum(map(len, out))
            out.append(self._expanded_at(start))
            start += 2 + (
                struct.unpack_from("<H", self.data, start)[0] & (COMPRESSED_META - 1)
            )
        return places, b"".join(out)

    def _xattr(self, cursor: Cursor) -> tuple[bytes, bytes]:
        """Read one xattr entry at the cursor, following a value lying elsewhere.

        Returns:
            The entry's whole name and value.

        Raises:
            FatalError: When the entry ends early, or names no namespace.

        """
        kind, length = cursor.take(XATTR_ENTRY)
        if kind & 0xFF >= len(PREFIXES):
            raise FatalError(
                message=DAMAGED + "an xattr is in no namespace SquashFS has"
            )
        name = PREFIXES[kind & 0xFF] + cursor.cut(length)
        width = cursor.take(XATTR_VAL)[0]
        value = cursor.cut(width)
        if kind & OUT_OF_LINE:
            at = place(self.xattr_places, REFERENCE.unpack(value)[0])
            width = XATTR_VAL.unpack_from(self.xattr_data, at)[0]
            value = self.xattr_data[at + XATTR_VAL.size : at + XATTR_VAL.size + width]
        return name, value

    def attributes(self, index: int) -> List:
        """Read the xattrs of xattr id `index`, each with its whole name.

        Returns:
            Each xattr's whole name and value, in the order they are stored.

        Raises:
            FatalError: When there is no such id, or its entries end early.

        """
        if XATTR.size * (index + 1) > len(self.xattr_ids):
            raise FatalError(message=DAMAGED + "no such xattr id")
        where, count, _ = XATTR.unpack_from(self.xattr_ids, XATTR.size * index)
        # An id's size is what stat() would tell, names and values with their ends,
        # not the bytes on disk: the entries are counted instead.
        cursor = Cursor(self.xattr_data, place(self.xattr_places, where))
        return tuple(self._xattr(cursor) for _ in range(count))

    def fragment(self, index: int) -> bytes:
        """Expand fragment `index`: the whole of the files packed into it.

        Returns:
            The fragment's bytes expanded.

        Raises:
            FatalError: When there is no such fragment, or it does not decompress.

        """
        if index not in self.expanded:
            if FRAGMENT.size * (index + 1) > len(self.fragments):
                raise FatalError(message=DAMAGED + "no such fragment")
            start, size, _ = FRAGMENT.unpack_from(self.fragments, FRAGMENT.size * index)
            raw = self._cut(start, size & (COMPRESSED - 1))
            self.expanded[index] = raw if size & COMPRESSED else inflate(raw)
        return self.expanded[index]

    def id(self, index: int) -> int:
        """Tell the uid or gid number `index` of the id table.

        Returns:
            The number the id table holds at `index`.

        Raises:
            FatalError: When the index is past the table.

        """
        if 4 * (index + 1) > len(self.ids):
            raise FatalError(message=DAMAGED + "an owner is not in the id table")
        return XATTR_VAL.unpack_from(self.ids, 4 * index)[0]

    def node(self, reference: int, number: int | None = None) -> Node:
        """Read the inode at `reference` as a node.

        Returns:
            The node; an inode met twice is one node.

        Raises:
            FatalError: When it is not an inode firebreak can read.

        """
        if reference in self.held:
            return self.held[reference]
        cursor = Cursor(self.inodes, place(self.inode_places, reference))
        kind, mode, uid, gid, mtime, held = cursor.take(BASE)
        if number is not None and held != number:
            raise FatalError(message=DAMAGED + "an entry points at another inode")
        owner = {
            "gid": self.id(gid),
            "mode": mode & 0o7777,
            "mtime": mtime,
            "uid": self.id(uid),
        }
        if kind in {Kind.FILE, FILE}:
            node, xattr = self._file(cursor, kind, owner)
        elif kind in {Kind.SYMLINK, Kind.SYMLINK + LONG}:
            node, xattr = self._symlink(cursor, kind, owner)
        elif kind in {Kind.DIR, Kind.DIR + LONG}:
            return self._directory(cursor, kind, reference, owner)
        elif kind in DEVICES:
            node, xattr = self._device(cursor, kind, owner)
        else:
            raise FatalError(message=DAMAGED + "an unknown inode type")
        return self._labelled(node, xattr, reference)

    def tree(self) -> Node:
        """Read the image's root directory, with everything below it.

        Returns:
            The root directory's node.

        """
        return self.node(self.root)


@dataclasses.dataclass(frozen=True)
class Super:
    """What a superblock says, beyond what says it is a SquashFS 4.0 image."""

    inodes: int
    fragments: int
    ids: int
    root: int
    id_table: int
    xattr_table: int
    inode_table: int
    directory_table: int
    fragment_table: int
    used: int  # bytes_used: where the image's own bytes end, padding aside


@dataclasses.dataclass
class Walk:
    """A tree walked in order: every node once, numbered, with its links and parent."""

    order: list[Node]
    numbers: dict[int, int]  # by the node's identity
    links: dict[int, int]
    parents: dict[int, int]


class Writer:
    """What is written while a tree becomes an image."""

    def __init__(self, root: Node) -> None:
        self.found = walk(root)
        self.order = self.found.order
        self.ids = owners(self.order)
        self.lists, self.data, self.held = xattrs(self.order)
        self.out = bytearray(SUPER.size) + block(struct.pack("<I", LEVEL))
        self.placements: dict[int, Placement] = {}
        self.fragments = self.files()

    def directories(self, references: list[int]) -> bytes:
        """Write every directory's entries into metadata blocks, noting where each went.

        Returns:
            The directory table.

        """
        chunks = [
            self.directory(node, references) if node.kind is Kind.DIR else b""
            for node in self.order
        ]
        places, table = stream(chunks)
        for node, place, chunk in zip(self.order, places, chunks, strict=True):
            if node.kind is Kind.DIR:
                self.placements[id(node)] = Placement(
                    entries=len(chunk) + EMPTY, start=place
                )
        return table

    def directory(self, node: Node, references: list[int]) -> bytes:
        """Write a directory's entries by name, under headers sharing an inode block.

        A header holds at most 256 entries whose inode numbers lie within 32767 of the
        first, in one metadata block of inodes.

        Returns:
            The entries' bytes.

        """
        groups: list[tuple[int, int, list[tuple[bytes, Kind, int, int]]]] = []
        for name in sorted(node.children):
            child = node.children[name]
            number = self.number(child)
            reference = references[number - 1]
            last = groups[-1] if groups else None
            if (
                last is None
                or len(last[2]) == ENTRIES
                or last[0] != reference >> 16
                or not -SHORT <= number - last[1] <= SHORT
            ):
                last = (reference >> 16, number, [])
                groups.append(last)
            last[2].append((os.fsencode(name), child.kind, number - last[1], reference))
        out = bytearray()
        for where, first, entries in groups:
            out += DIR_HEADER.pack(len(entries) - 1, where, first)
            out += b"".join(starmap(entry_of, entries))
        return bytes(out)

    def files(self) -> list[tuple[int, int]]:
        """Write every file's blocks and the fragments.

        Returns:
            Each fragment's place in the image and its stored size with its flag.

        """
        raws, tails, self.placements = cut(self.order)
        squeezed = squeeze_all([*raws, *tails])
        for node in self.order:
            if node.kind is not Kind.FILE:
                continue
            placement = self.placements[id(node)]
            mine = squeezed[placement.raw : placement.raw + placement.cut]
            placement.start = len(self.out)
            placement.blocks = tuple(len(body) | stored for body, stored in mine)
            self.out += b"".join(body for body, _ in mine)  # the sizes are in the inode
        fragments = []
        for body, stored in squeezed[len(raws) :]:
            fragments.append((len(self.out), len(body) | stored))
            self.out += body
        return fragments

    def image(self) -> bytes:
        """Put the image together: the data, the tables, and the superblock over them.

        A directory's inode says where its entries are, and an entry says where its
        inode is. The directory inodes therefore go last, in blocks stored as they are:
        their places are arithmetic, and known before an entry is written.

        Returns:
            The image.

        """
        others = [node for node in self.order if node.kind is not Kind.DIR]
        directories = [node for node in self.order if node.kind is Kind.DIR]
        table, places = pack([self.inode(node) for node in others])
        references = self.references(others, places, directories, len(table))
        entries = self.directories(references)
        inodes = table + stored(b"".join(self.inode(node) for node in directories))
        out = self.out + inodes + entries
        out, *places = self.tables(out)
        image = self.superblock(out, references, (len(inodes), *places))
        return bytes(image) + bytes(-len(image) % PAD)

    def inode(self, node: Node) -> bytes:
        """Write one node as an inode, saying where its blocks or its entries are.

        Returns:
            The inode's bytes.

        Raises:
            FatalError: When the node is of no kind firebreak writes.

        """
        head = node.mode, self.ids[node.uid], self.ids[node.gid], node.mtime
        count = self.links(node)
        attribute = self.lists.get(node.xattrs, NO_XATTR)
        tail = struct.pack("<I", attribute) if attribute != NO_XATTR else b""
        if node.kind is Kind.FILE:
            placement = self.placements[id(node)]
            return (
                BASE.pack(FILE, *head, self.number(node))
                + LREG.pack(
                    placement.start,
                    len(node.content),
                    0,
                    count,
                    *placement.tail,
                    attribute,
                )
                + struct.pack(f"<{len(placement.blocks)}I", *placement.blocks)
            )
        if node.kind is Kind.DIR:
            placement = self.placements.get(id(node), Placement())
            return BASE.pack(Kind.DIR + LONG, *head, self.number(node)) + LDIR.pack(
                count,
                placement.entries,
                placement.start >> 16,
                self.found.parents[id(node)],
                0,
                placement.start & 0xFFFF,
                attribute,
            )
        kind = node.kind + (LONG if attribute != NO_XATTR else 0)
        if node.kind is Kind.SYMLINK:
            return (
                BASE.pack(kind, *head, self.number(node))
                + SYMLINK.pack(count, len(node.content))
                + node.content
                + tail
            )
        if node.kind in DEVICES:
            return (
                BASE.pack(kind, *head, self.number(node))
                + DEVICE.pack(count, device_number(node.major, node.minor))
                + tail
            )
        raise FatalError(message="a node of this kind is not written")

    def links(self, node: Node) -> int:
        """Tell how many names a node has.

        Returns:
            How many names the node has.

        """
        if node.kind is Kind.DIR:
            return 2 + sum(child.kind is Kind.DIR for child in node.children.values())
        return self.found.links[id(node)]

    def number(self, node: Node) -> int:
        """Tell a node's inode number.

        Returns:
            The number the walk gave it.

        """
        return self.found.numbers[id(node)]

    def references(
        self, others: list[Node], places: list[int], directories: list[Node], table: int
    ) -> list[int]:
        """Tell every node's reference: the others' as packed, the directories' by where
        the stored blocks after them will hold them.

        Returns:
            Each node's reference, by inode number less one.

        """
        references = [0] * len(self.order)
        for node, place in zip(others, places, strict=True):
            references[self.number(node) - 1] = place
        for index, node in enumerate(directories):
            count, within = divmod(index, DIRECTORIES)
            references[self.number(node) - 1] = (table + count * STORED) << 16 | (
                within * (BASE.size + LDIR.size)
            )
        return references

    def superblock(
        self, out: bytearray, references: list[int], places: tuple[int, ...]
    ) -> bytearray:
        """Write the superblock over the image's first 96 bytes.

        Returns:
            The image, complete.

        """
        out[: SUPER.size] = SUPER.pack(
            MAGIC,
            len(self.order),
            MKFS_TIME,
            BLOCK,
            len(self.fragments),
            COMPRESSOR,
            BLOCK_LOG,
            OPTIONS,
            len(self.ids),
            4,
            0,
            references[0],
            len(out),
            places[2],
            places[3],
            len(self.out),
            len(self.out) + places[0],
            places[1],
            NONE,
        )
        return out

    def tables(self, out: bytearray) -> tuple[bytearray, int, int, int]:
        """Write the fragment, id and xattr tables after the inode and directory tables.

        Returns:
            The image so far, and where the fragment table's index, the id table's
            index and the xattr table's header were put, for the superblock.

        """
        fragments = b"".join(
            starmap(FRAGMENT.pack, ((*fragment, 0) for fragment in self.fragments))
        )
        table, index = indexed(fragments, len(out))
        out += table
        fragment_at = len(out) - len(table) + index
        table, index = indexed(struct.pack(f"<{len(self.ids)}I", *self.ids), len(out))
        out += table
        id_at = len(out) - len(table) + index
        xattr_at = NONE
        if self.held:
            out, xattr_at = self.xattrs(out)
        return out, fragment_at, id_at, xattr_at

    def xattrs(self, out: bytearray) -> tuple[bytearray, int]:
        """Write the xattr data, the ids, the header that names both, and the index.

        Returns:
            The image so far and where the header was put, which the superblock names.

        """
        out += self.data
        table, index = indexed(b"".join(starmap(XATTR.pack, self.held)), len(out))
        out += table[:index]
        at = len(out)
        out += XATTR_TABLE.pack(len(out) - index - len(self.data), len(self.held), 0)
        return out + table[index:], at


def block(raw: bytes) -> bytes:
    """Give one metadata block, headed by its size and how it is stored.

    Returns:
        The block: its two-byte header and its body.

    """
    body, stored = squeeze(raw)
    return struct.pack("<H", len(body) | (stored >> 9)) + body


def cut(order: list[Node]) -> tuple[list[bytes], list[bytes], dict[int, Placement]]:
    """Cut every file into blocks and tail ends.

    Returns:
        The blocks to write, the fragments' contents, and where each file's went.

    """
    raws: list[bytes] = []
    tails: list[bytes] = []
    buffer = bytearray()
    placements: dict[int, Placement] = {}
    for node in order:
        if node.kind is not Kind.FILE:
            continue
        content = node.content
        placement = placements[id(node)] = Placement(raw=len(raws))
        if len(content) < BLOCK:
            # As mksquashfs: a file under a block whole is packed into a fragment with
            # others its size; a larger one takes blocks of its own, the last one short.
            if content:
                if len(buffer) + len(content) > BLOCK:
                    tails.append(bytes(buffer))
                    buffer = bytearray()
                placement.tail = len(tails), len(buffer)
                buffer += content
            continue
        placement.cut = -(-len(content) // BLOCK)
        raws += [content[at : at + BLOCK] for at in range(0, len(content), BLOCK)]
    if buffer:
        tails.append(bytes(buffer))
    return raws, tails, placements


def device_major_minor(device: int, *, long: bool) -> tuple[int, int]:
    """Split a device number as SquashFS stores it, the short or the long way.

    Returns:
        The major and the minor number.

    """
    if long:
        return (device & 0xFFF00) >> 8, (device & 0xFF) | ((device >> 12) & 0xFFF00)
    return (device >> 8) & 0xFF, device & 0xFF


def device_number(major: int, minor: int) -> int:
    """Join a device's numbers the long way, which is how they are written.

    Returns:
        The number as the long inode types store it.

    """
    return (minor & 0xFF) | (major << 8) | ((minor & ~0xFF) << 12)


def entry_of(name: bytes, kind: Kind, number: int, reference: int) -> bytes:
    """Write a directory entry: its inode's block is its header's.

    Returns:
        The entry's bytes, with the inode's number less the header's first.

    """
    return DIR_ENTRY.pack(reference & 0xFFFF, number, kind, len(name) - 1) + name


def indexed(data: bytes, at: int) -> tuple[bytes, int]:
    """Cut a table into metadata blocks for the image at `at`, the index of them after.

    Returns:
        The bytes to write and where in them the index begins.

    """
    offsets = []
    out = bytearray()
    for start in range(0, len(data), METADATA):
        offsets.append(at + len(out))
        out += block(data[start : start + METADATA])
    return bytes(out) + struct.pack(f"<{len(offsets)}Q", *offsets), len(out)


def inflate(raw: bytes) -> bytes:
    """Expand a block SquashFS says is compressed.

    Returns:
        The block's bytes expanded.

    Raises:
        FatalError: When zstd cannot read it.

    """
    try:
        return zstandard.ZstdDecompressor().decompressobj().decompress(raw)
    except zstandard.ZstdError as error:
        raise FatalError(message=DAMAGED + "a block does not decompress") from error


def kept(raw: bytes) -> bytes:
    """Give one metadata block stored as it is, so that its size is known beforehand.

    Returns:
        The block: its two-byte header and the bytes as they are.

    """
    return struct.pack("<H", len(raw) | COMPRESSED_META) + raw


def owners(order: list[Node]) -> dict[int, int]:
    """Index every uid and gid of a tree, in order of meeting.

    Returns:
        Each number with its index in the id table.

    """
    found: dict[int, int] = {}
    for node in order:
        for number in (node.uid, node.gid):
            found.setdefault(number, len(found))
    return found


def pack(inodes: list[bytes]) -> tuple[bytes, list[int]]:
    """Pack inodes into metadata blocks, none split over two.

    Returns:
        The blocks and each inode's reference, in order.

    Raises:
        FatalError: When an inode is too large for a block.

    """
    out = bytearray()
    references = []
    buffer = bytearray()
    start = 0  # where the block being filled will be written
    for held in inodes:
        if len(held) > METADATA:
            raise FatalError(
                message="a file is too large for SquashFS in 128 KB blocks"
            )
        if len(buffer) + len(held) > METADATA:
            out += block(bytes(buffer))
            buffer = bytearray()
            start = len(out)
        references.append((start << 16) | len(buffer))
        buffer += held
    out += block(bytes(buffer))
    return bytes(out), references


def place(places: dict[int, int], reference: int) -> int:
    """Tell where in an expanded table a reference points.

    Returns:
        Where the reference points, in the bytes `places` was made for.

    Raises:
        FatalError: When the reference names a block that is not there.

    """
    if reference >> 16 not in places:
        raise FatalError(
            message=DAMAGED + "a reference names a block that is not there"
        )
    return places[reference >> 16] + (reference & 0xFFFF)


def read(data: bytes) -> Node:
    """Read a SquashFS image whole.

    Returns:
        Its root directory, with every file's bytes, owner, mode and xattrs below it.
        A FatalError ends the reading when it is not a zstd SquashFS 4.0 image, or is
        damaged.

    """
    return Reader(data).tree()


# The xattrs of a node with its SELinux label replaced, or added where it has none.
def relabeled(held: List, label: bytes) -> List:
    return (
        *((name, value) for name, value in held if name != SELINUX),
        (SELINUX, label),
    )


def same(one: Node, other: Node, path: str = "") -> None:
    """Compare two trees, node by node.

    Raises:
        FatalError: Naming the first node that differs, and in what.

    """
    for field in ("kind", "mode", "uid", "gid", "mtime", "content", "major", "minor"):
        if getattr(one, field) != getattr(other, field):
            raise FatalError(message=f"/{path} differs in {field}")
    if sorted(one.xattrs) != sorted(other.xattrs):
        raise FatalError(message=f"/{path} differs in its xattrs")
    if one.children.keys() != other.children.keys():
        raise FatalError(message=f"/{path} holds other entries")
    for name, child in one.children.items():
        same(child, other.children[name], f"{path}/{name}" if path else name)


def squeeze(raw: bytes) -> tuple[bytes, int]:
    """Compress one block with zstd, and give the flag for its size.

    Returns:
        The bytes to write and the flag: 0 when they are compressed, `COMPRESSED` when
        the block is better stored as it is.

    """
    compressor = getattr(LOCAL, "compressor", None)
    if compressor is None:
        compressor = LOCAL.compressor = zstandard.ZstdCompressor(
            level=LEVEL, write_checksum=False, write_content_size=False
        )
    packed_bytes = compressor.compress(raw)
    return (raw, COMPRESSED) if len(packed_bytes) >= len(raw) else (packed_bytes, 0)


def squeeze_all(raws: list[bytes]) -> list[tuple[bytes, int]]:
    """Squeeze every block, as many at once as there are threads.

    Returns:
        Each block with the flag for its size, in order.

    """
    with ThreadPoolExecutor() as pool:
        return list(pool.map(squeeze, raws, chunksize=16))


def stored(inodes: bytes) -> bytes:
    """Pass inodes through blocks stored as they are.

    Returns:
        The blocks.

    """
    return b"".join(
        kept(inodes[at : at + METADATA]) for at in range(0, len(inodes), METADATA)
    )


def stream(chunks: list[bytes]) -> tuple[list[int], bytes]:
    """Pass chunks through metadata blocks, free to straddle them.

    Returns:
        Each chunk's reference and the blocks.

    """
    references = []
    out = bytearray()
    buffer = bytearray()
    start = 0  # where the block being filled will be written
    for chunk in chunks:
        references.append((start << 16) | len(buffer))
        buffer += chunk
        while len(buffer) >= METADATA:
            out += block(bytes(buffer[:METADATA]))
            buffer = buffer[METADATA:]
            start = len(out)
    out += block(bytes(buffer))
    return references, bytes(out)


def superblock(data: bytes) -> Super:
    """Read the superblock.

    Returns:
        What it says about an image firebreak can read.

    Raises:
        FatalError: When it is not a zstd SquashFS 4.0 image with 128 KB blocks.

    """
    if len(data) < SUPER.size:
        raise FatalError(message=DAMAGED + "no superblock")
    fields = SUPER.unpack_from(data)
    if fields[0] != MAGIC or fields[9:11] != (4, 0):
        raise FatalError(message="this is not a SquashFS 4.0 image")
    if fields[5] != COMPRESSOR or (fields[3], fields[6]) != (BLOCK, BLOCK_LOG):
        raise FatalError(message="only zstd in 128 KB blocks is read")
    return Super(
        fields[1],
        fields[4],
        fields[8],
        fields[11],
        fields[13],
        fields[14],
        fields[15],
        fields[16],
        fields[17],
        fields[12],
    )


def walk(root: Node) -> Walk:
    """Walk a tree, numbering its nodes in order, each directory before what it holds.

    Returns:
        Every node once, its number, how many names it has and its parent's number.

    """
    found = Walk([], {}, {}, {})

    def visit(node: Node, parent: int) -> None:
        found.links[id(node)] = found.links.get(id(node), 0) + 1
        if id(node) in found.numbers:
            return
        found.numbers[id(node)] = len(found.order) + 1
        found.parents[id(node)] = parent
        found.order.append(node)
        if node.kind is Kind.DIR:
            for name in sorted(node.children):
                visit(node.children[name], found.numbers[id(node)])

    visit(root, 1)
    return found


def write(root: Node) -> bytes:
    """Write a tree as a SquashFS image, the way mksquashfs lays one out.

    Returns:
        The image. A FatalError ends the writing when a file is too large for
        SquashFS, or an xattr is in no namespace it has.

    """
    return Writer(root).image()


def xattrs(
    order: list[Node],
) -> tuple[dict[List, int], bytes, list[tuple[int, int, int]]]:
    """Write the xattrs of a tree.

    Returns:
        Every list as an id, the xattrs in metadata blocks, and for each list its
        reference, its count of entries and the size stat() would tell.

    Raises:
        FatalError: When an xattr is in no namespace SquashFS has.

    """
    out = bytearray()
    buffer = bytearray()
    ids: dict[List, int] = {}
    lists: list[tuple[int, int, int]] = []

    def space(piece: bytes) -> int:
        """Add one entry's name or value, never split over two blocks.

        Returns:
            The reference of the piece: its block's place in the data and its offset.

        """
        nonlocal buffer
        if len(buffer) + len(piece) > METADATA:
            out.extend(block(bytes(buffer)))
            buffer = bytearray()
        reference = (len(out) << 16) | len(buffer)
        buffer += piece
        return reference

    for node in order:
        if not node.xattrs or node.xattrs in ids:
            continue
        ids[node.xattrs] = len(lists)
        first = None  # the reference of the first entry, 0 where the data begins
        size = 0
        for name, value in node.xattrs:
            prefix = next((known for known in PREFIXES if name.startswith(known)), None)
            if prefix is None:
                raise FatalError(message="an xattr is in no namespace SquashFS has")
            entry = XATTR_ENTRY.pack(PREFIXES.index(prefix), len(name) - len(prefix))
            where = space(entry + name[len(prefix) :])
            space(XATTR_VAL.pack(len(value)) + value)
            first = where if first is None else first
            size += len(name) + 1 + len(value)
        lists.append((first, len(node.xattrs), size))
    out += block(bytes(buffer))
    return ids, bytes(out), lists
