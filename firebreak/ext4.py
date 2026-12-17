"""An ext4 system image: its tree as the SquashFS reader gives one, and a tree's changes
written back into the stock image.

Laser's `/system` is ext4 on eMMC where the NAND Echoes' is SquashFS. The stock image
is read as a tree, the rooted image's edits are made to it as to any other, and each
node that then differs from the stock image is written into that image in place, so the
image keeps its size and everything firebreak does not touch keeps its place. Only what
the stock image holds is kept: an image with another feature, or one a running system
left unclean, is refused.
"""

from __future__ import annotations

import dataclasses
import os
import re
import struct
from typing import TYPE_CHECKING

from firebreak import squashfs
from firebreak.ubi import require
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Iterator

BLOCK_UNINIT = 0x2
CHAR = 0x2000
CLEAN = 1
COMPAT = 0x4 | 0x8 | 0x10
DAMAGED = "the ext4 image is damaged: "
DEEPEST = 5
DEVICE = 0x6000
DIR = 0x4000
DOTS = frozenset({b".", b".."})
ENTRY = struct.Struct("<IHBB")
EXTENTS = 0x80000
EXTENT_FILES = 0x40
EXTENT_HEADER = struct.Struct("<HHHHI")
EXTENT_INDEX = struct.Struct("<IIHH")
EXTENT_LEAF = struct.Struct("<IHHI")
FILE = 0x8000
INCOMPAT = 0x2 | EXTENT_FILES | 0x200
INLINE = 4
INODE_UNINIT = 0x1
KINDS = {
    0x1000: squashfs.Kind.FIFO,
    CHAR: squashfs.Kind.CHAR,
    DIR: squashfs.Kind.DIR,
    DEVICE: squashfs.Kind.BLOCK,
    FILE: squashfs.Kind.FILE,
    0xA000: squashfs.Kind.SYMLINK,
    0xC000: squashfs.Kind.SOCKET,
}
LONGEST = 0x8000
LUMP = 8
MAGIC = 0xEF53
NOATIME = 0x80
OLD_INODE = 128
PREFIXES = (
    (2, b"system.posix_acl_access"),
    (3, b"system.posix_acl_default"),
    (8, b"system.richacl"),
    (6, b"security."),
    (4, b"trusted."),
    (1, b"user."),
    (7, b"system."),
)
ROOT = 2
RO_COMPAT = 0x1 | 0x2 | 0x8 | 0x10 | 0x20 | 0x40
SPARSE = 0x1
TREE_MAGIC = 0xF30A
TYPES = {
    squashfs.Kind.FIFO: 5,
    squashfs.Kind.CHAR: 3,
    squashfs.Kind.DIR: 2,
    squashfs.Kind.BLOCK: 4,
    squashfs.Kind.FILE: 1,
    squashfs.Kind.SOCKET: 6,
    squashfs.Kind.SYMLINK: 7,
}
XATTR = 0xEA020000
XATTR_BLOCK = 32


class Image:
    def __init__(self, data: bytes | bytearray) -> None:
        require(len(data) >= 3 * 1024, DAMAGED + "it is too short")
        self.data = data
        sb = bytes(data[1024:2048])
        require(word(sb, 0x38, 2) == MAGIC, "the image is not an ext4 filesystem")
        self.size = 1024 << word(sb, 0x18, 4)
        self.blocks = word(sb, 0x04, 4)
        require(
            self.size in {1024, 2048, 4096} and self.blocks * self.size <= len(data),
            DAMAGED + "its size or its block size differs",
        )
        for had, kept, kind in (
            (word(sb, 0x5C, 4), COMPAT, "compat"),
            (word(sb, 0x60, 4), INCOMPAT, "incompat"),
            (word(sb, 0x64, 4), RO_COMPAT, "ro_compat"),
        ):
            require(
                not had & ~kept,
                "The image's ext4 has "
                + ("an incompat" if kind == "incompat" else f"a {kind}")
                + " feature this does not keep",
            )
        require(word(sb, 0x60, 4) & EXTENT_FILES, "The image's ext4 has no extents")
        require(
            word(sb, 0x3A, 2) == CLEAN,
            "The image's ext4 is not clean, as a running system leaves it",
        )
        require(
            word(sb, 0xFE, 2) in {0, 32},
            DAMAGED + "its group descriptors are not 32 bytes",
        )
        self.first = word(sb, 0x14, 4)
        self.per_group = word(sb, 0x20, 4)
        self.inodes_per_group = word(sb, 0x28, 4)
        self.inode_size = word(sb, 0x58, 2)
        require(
            self.inode_size >= OLD_INODE
            and self.per_group > 0
            and self.inodes_per_group > 0,
            DAMAGED + "its inode table differs",
        )
        self.groups = -(-(self.blocks - self.first) // self.per_group)
        self.backups = (
            backed(self.groups)
            if word(sb, 0x64, 4) & SPARSE
            else frozenset(range(1, self.groups))
        )
        self.gdt = (self.first + 1) * self.size
        self.uuid = sb[0x68:0x78]
        self.reserved = word(sb, 0x54, 4) - 1
        extra = word(self.inode(ROOT), 0x80, 2)
        self.extra = extra if self.inode_size > OLD_INODE else 0
        for group in range(self.groups):
            desc = self.descriptor(group)
            require(
                word(desc, 0x1E, 2) == self.checksum(group, desc),
                DAMAGED + "a group descriptor's checksum differs",
            )

    def attributes(self, raw: bytes) -> squashfs.List:
        base = (
            OLD_INODE + word(raw, 0x80, 2)
            if self.inode_size > OLD_INODE
            else self.inode_size
        )
        held = listed(raw[base : self.inode_size])
        external = word(raw, 0x68, 4)
        if external:
            held += listed(self.block(external), whole=True)
        return tuple(sorted(held))

    def block(self, number: int) -> bytes:
        at = number * self.size
        return bytes(self.data[at : at + self.size])

    def checksum(self, group: int, desc: bytes) -> int:
        crc = 0xFFFF
        for byte in self.uuid + struct.pack("<I", group) + desc[:0x1E]:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
        return crc

    def children(self, raw: bytes) -> dict[str, int]:
        found = {}
        data = self.content(raw)
        for at in range(0, len(data), self.size):
            block = data[at : at + self.size]
            pos = 0
            while pos + 8 <= self.size:
                child, rec_len, name_len, _ = entry(block, pos)
                name = block[pos + 8 : pos + 8 + name_len]
                if child and name not in DOTS:
                    found[os.fsdecode(name)] = child
                pos += rec_len
        return found

    def content(self, raw: bytes) -> bytes:
        size = word(raw, 4, 4) | word(raw, 0x6C, 4) << 32
        if size == 0:
            return b""
        require(
            word(raw, 0x20, 4) & EXTENTS, DAMAGED + "a file is not mapped by extents"
        )
        out = bytearray()
        for logical, length, physical in sorted(self.extents(raw[0x28:0x64])):
            hole = logical * self.size - len(out)
            require(hole >= 0, DAMAGED + "a file's extents overlap")
            out += bytes(hole)
            if physical < 0:
                out += bytes(length * self.size)
            else:
                at = physical * self.size
                out += self.data[at : at + length * self.size]
        out += bytes(max(0, size - len(out)))
        return bytes(out[:size])

    def descriptor(self, group: int) -> bytes:
        at = self.gdt + 32 * group
        return bytes(self.data[at : at + 32])

    def extents(self, node: bytes) -> list[tuple[int, int, int]]:
        require(
            len(node) >= EXTENT_HEADER.size,
            DAMAGED + "an extent tree is cut short",
        )
        magic, entries, _, depth, _ = EXTENT_HEADER.unpack_from(node)
        require(
            magic == TREE_MAGIC and depth <= DEEPEST,
            DAMAGED + "an extent header differs",
        )
        found = []
        for index in range(entries):
            at = 12 + 12 * index
            require(at + 12 <= len(node), DAMAGED + "an extent tree is cut short")
            if depth == 0:
                logical, length, high, low = EXTENT_LEAF.unpack_from(node, at)
                found.append((
                    logical,
                    length & (LONGEST - 1),
                    -1 if length & LONGEST else high << 32 | low,
                ))
            else:
                _, low, high, _ = EXTENT_INDEX.unpack_from(node, at)
                found.extend(self.extents(self.block(high << 32 | low)))
        return found

    def held(self, raw: bytes, kind: squashfs.Kind) -> bytes:
        if kind is not squashfs.Kind.SYMLINK:
            return self.content(raw) if kind is squashfs.Kind.FILE else b""
        if word(raw, 0x1C, 4):
            return self.content(raw)
        return raw[0x28 : 0x28 + word(raw, 4, 4)]

    def indexes(self, node: bytes) -> list[int]:
        require(
            len(node) >= EXTENT_HEADER.size,
            DAMAGED + "an extent tree is cut short",
        )
        magic, entries, _, depth, _ = EXTENT_HEADER.unpack_from(node)
        require(
            magic == TREE_MAGIC and depth <= DEEPEST,
            DAMAGED + "an extent header differs",
        )
        found = []
        for index in range(entries):
            if depth:
                _, low, high, _ = EXTENT_INDEX.unpack_from(node, 12 + 12 * index)
                leaf = high << 32 | low
                found += [leaf, *self.indexes(self.block(leaf))]
        return found

    def inode(self, ino: int) -> bytes:
        group, index = divmod(ino - 1, self.inodes_per_group)
        at = word(self.descriptor(group), 8, 4) * self.size + index * self.inode_size
        return bytes(self.data[at : at + self.inode_size])

    def node(self, ino: int) -> squashfs.Node:
        raw = self.inode(ino)
        mode = word(raw, 0, 2)
        require((mode & 0xF000) in KINDS, DAMAGED + "an inode is of no kind ext4 has")
        kind = KINDS[mode & 0xF000]
        return squashfs.Node(
            kind,
            mode & 0o7777,
            word(raw, 2, 2) | word(raw, 0x78, 2) << 16,
            word(raw, 0x18, 2) | word(raw, 0x7A, 2) << 16,
            word(raw, 0x10, 4),
            self.held(raw, kind),
            *(
                numbers(raw)
                if kind in {squashfs.Kind.CHAR, squashfs.Kind.BLOCK}
                else ()
            ),
            children={name: self.node(ino) for name, ino in self.children(raw).items()}
            if kind is squashfs.Kind.DIR
            else {},
            xattrs=self.attributes(raw),
        )


class Editor(Image):
    def __init__(self, data: bytearray) -> None:
        super().__init__(data)
        self.seen: dict[int, bytes] = {}

    def add(self, holder: int, name: str, ino: int, kind: squashfs.Kind) -> None:
        encoded = os.fsencode(name)
        raw = self.inode(holder)
        blocks = blocks_of(self, raw)
        require(-1 not in blocks, DAMAGED + "a directory has a hole")
        for physical in blocks:
            if fit(self, physical, encoded, ino, TYPES[kind]):
                return
        self.drop(number for number in self.indexes(raw[0x28:0x64]))
        start, _ = self.give(1)[0]
        block = bytearray(self.size)
        ENTRY.pack_into(block, 0, ino, self.size, len(encoded), TYPES[kind])
        block[8 : 8 + len(encoded)] = encoded
        self.put(start, bytes(block))
        self.map(holder, raw, runs([*blocks, start]), word(raw, 4, 4) + self.size)

    def attribute(self, ino: int, raw: bytes, held: squashfs.List) -> None:
        require(
            word(raw, 0x68, 4) == 0,
            "The rooted image relabels a node whose attributes lie in a block of"
            " their own",
        )
        base = OLD_INODE + self.extra
        room = self.inode_size - base
        entries, body = bytearray(), bytearray(room)
        at = room
        for name, value in sorted(held):
            index, rest = prefix_of(name)
            at -= -(-len(value) // 4) * 4
            require(at >= 0, "A node's attributes do not fit in its inode")
            entries += struct.pack(
                "<BBHIII", len(rest), index, at - 4, 0, len(value), 0
            )
            entries += rest.ljust(-(-len(rest) // 4) * 4, b"\0")
            body[at : at + len(value)] = value
        require(8 + len(entries) <= at, "A node's attributes do not fit in its inode")
        struct.pack_into("<I", body, 0, XATTR)
        body[4 : 4 + len(entries)] = entries
        changed = bytearray(raw)
        changed[base:] = body
        self.put_inode(ino, bytes(changed))

    def count(self, at: int, delta: int) -> None:
        old = word(self.data, 1024 + at, 4)
        self.data[1024 + at : 1024 + at + 4] = (old + delta).to_bytes(4, "little")

    def create(self, holder: int, name: str, node: squashfs.Node, path: str) -> None:
        if node.kind is squashfs.Kind.DIR:
            self.sync(self.directory(holder, name, node), node, path)
        else:
            require(
                node.kind is squashfs.Kind.FILE,
                "The rooted image adds a node that is neither a file nor a directory",
            )
            self.file(holder, name, node)

    def descriptor_put(self, group: int, desc: bytearray) -> None:
        struct.pack_into("<H", desc, 0x1E, self.checksum(group, desc))
        at = self.gdt + 32 * group
        self.data[at : at + 32] = desc

    def directory(self, holder: int, name: str, node: squashfs.Node) -> int:
        ino = self.inode_take()
        start, _ = self.give(1)[0]
        block = bytearray(self.size)
        ENTRY.pack_into(block, 0, ino, 12, 1, 2)
        block[8] = ord(".")
        ENTRY.pack_into(block, 12, holder, self.size - 12, 2, 2)
        block[20:22] = b".."
        self.put(start, bytes(block))
        self.map(ino, self.fresh(node, DIR, 2), [(start, 1)], self.size)
        self.attribute(ino, self.inode(ino), node.xattrs)
        self.add(holder, name, ino, squashfs.Kind.DIR)
        parent = bytearray(self.inode(holder))
        struct.pack_into("<H", parent, 0x1A, word(parent, 0x1A, 2) + 1)
        self.put_inode(holder, bytes(parent))
        group = divmod(ino - 1, self.inodes_per_group)[0]
        desc = bytearray(self.descriptor(group))
        struct.pack_into("<H", desc, 0x10, word(desc, 0x10, 2) + 1)
        self.descriptor_put(group, desc)
        return ino

    def drop(self, blocks: Iterator[int]) -> None:
        freed: dict[int, int] = {}
        for number in blocks:
            group, bit = divmod(number - self.first, self.per_group)
            bitmap = word(self.descriptor(group), 0, 4)
            used = int.from_bytes(self.block(bitmap), "little")
            require(used >> bit & 1, DAMAGED + "a file names a free block")
            self.put(bitmap, (used & ~(1 << bit)).to_bytes(self.size, "little"))
            freed[group] = freed.get(group, 0) + 1
        for group, count in freed.items():
            desc = bytearray(self.descriptor(group))
            struct.pack_into("<H", desc, 0x0C, word(desc, 0x0C, 2) + count)
            self.descriptor_put(group, desc)
            self.count(0x0C, count)

    def file(self, holder: int, name: str, node: squashfs.Node) -> None:
        ino = self.inode_take()
        self.store(ino, self.fresh(node, FILE, 1), node.content)
        self.attribute(ino, self.inode(ino), node.xattrs)
        self.add(holder, name, ino, squashfs.Kind.FILE)

    def finish(self) -> None:
        used = 32 * self.groups
        for group in self.backups:
            at = (self.first + group * self.per_group) * self.size
            self.data[at + 0x0C : at + 0x14] = self.data[1024 + 0x0C : 1024 + 0x14]
            self.data[at + self.size : at + self.size + used] = self.data[
                self.gdt : self.gdt + used
            ]

    def fresh(self, node: squashfs.Node, kind: int, links: int) -> bytes:
        raw = bytearray(self.inode_size)
        struct.pack_into("<HH", raw, 0, kind | node.mode, node.uid & 0xFFFF)
        struct.pack_into("<III", raw, 8, node.mtime, node.mtime, node.mtime)
        struct.pack_into("<HHH", raw, 0x18, node.gid & 0xFFFF, links, 0)
        struct.pack_into("<I", raw, 0x20, EXTENTS | NOATIME)
        EXTENT_HEADER.pack_into(raw, 0x28, TREE_MAGIC, 0, INLINE, 0, 0)
        struct.pack_into("<HH", raw, 0x78, node.uid >> 16, node.gid >> 16)
        if self.extra:
            struct.pack_into("<H", raw, 0x80, self.extra)
        return bytes(raw)

    def give(self, count: int) -> list[tuple[int, int]]:
        for least in (LUMP, 1):
            found = self.sought(count, least)
            if found is not None:
                runs, touched = found
                for group, bitmap, used, desc in touched:
                    self.put(bitmap, used.to_bytes(self.size, "little"))
                    self.descriptor_put(group, desc)
                self.count(0x0C, -count)
                return runs
        raise FatalError(message="The stock image has no room left for the rooted one")

    def inode_take(self) -> int:
        for group in range(self.groups):
            desc = bytearray(self.descriptor(group))
            if word(desc, 0x12, 2) & INODE_UNINIT:
                continue
            bitmap = word(desc, 4, 4)
            used = int.from_bytes(self.block(bitmap), "little")
            free = ~used & ((1 << self.inodes_per_group) - 1)
            if not group:
                free &= ~((1 << self.reserved) - 1)
            if not free:
                continue
            index = (free & -free).bit_length() - 1
            boundary = self.inodes_per_group - word(desc, 0x1C, 2)
            for taken in range(boundary, index + 1):
                self.put_inode(
                    group * self.inodes_per_group + taken + 1, bytes(self.inode_size)
                )
            struct.pack_into(
                "<H",
                desc,
                0x1C,
                min(word(desc, 0x1C, 2), self.inodes_per_group - index - 1),
            )
            self.put(bitmap, (used | 1 << index).to_bytes(self.size, "little"))
            struct.pack_into("<H", desc, 0x0E, word(desc, 0x0E, 2) - 1)
            self.descriptor_put(group, desc)
            self.count(0x10, -1)
            return group * self.inodes_per_group + index + 1
        raise FatalError(message="The stock image has no free inode left to give")

    def map(self, ino: int, raw: bytes, runs: list[tuple[int, int]], size: int) -> None:
        count, root = extent_tree(self, runs)
        changed = bytearray(raw)
        changed[0x28:0x64] = root
        sectors = (sum(length for _, length in runs) + count) * (self.size // 512)
        if word(changed, 0x68, 4):
            sectors += self.size // 512
        struct.pack_into("<I", changed, 0x1C, sectors)
        struct.pack_into("<H", changed, 0x74, 0)
        struct.pack_into("<I", changed, 4, size)
        struct.pack_into("<I", changed, 0x6C, size >> 32)
        self.put_inode(ino, bytes(changed))

    def meta(self, ino: int, raw: bytes, node: squashfs.Node) -> None:
        changed = bytearray(raw)
        struct.pack_into(
            "<HH", changed, 0, word(raw, 0, 2) & 0xF000 | node.mode, node.uid & 0xFFFF
        )
        struct.pack_into("<H", changed, 0x18, node.gid & 0xFFFF)
        struct.pack_into("<I", changed, 0x10, node.mtime)
        struct.pack_into("<HH", changed, 0x78, node.uid >> 16, node.gid >> 16)
        if changed != raw:
            self.put_inode(ino, bytes(changed))
        if self.attributes(raw) != tuple(sorted(node.xattrs)):
            self.attribute(ino, bytes(changed), node.xattrs)

    def put(self, number: int, block: bytes) -> None:
        at = number * self.size
        self.data[at : at + self.size] = block

    def put_inode(self, ino: int, raw: bytes) -> None:
        group, index = divmod(ino - 1, self.inodes_per_group)
        at = word(self.descriptor(group), 8, 4) * self.size + index * self.inode_size
        self.data[at : at + self.inode_size] = raw

    def sought(
        self, count: int, least: int
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int, int, bytearray]]] | None:
        left, runs, touched = count, [], []
        for group in range(self.groups):
            desc = bytearray(self.descriptor(group))
            if word(desc, 0x12, 2) & BLOCK_UNINIT:
                continue
            bitmap = word(desc, 0, 4)
            width = min(
                self.per_group, self.blocks - self.first - group * self.per_group
            )
            before = int.from_bytes(self.block(bitmap), "little")
            used, base = before, self.first + group * self.per_group
            free = f"{~used & ((1 << width) - 1):b}".zfill(width)[::-1]
            for run in re.finditer(r"1+", free):
                if run.end() - run.start() < least:
                    continue
                length = min(run.end() - run.start(), left, LONGEST - 1)
                runs.append((base + run.start(), length))
                used |= ((1 << length) - 1) << run.start()
                left -= length
                if not left:
                    break
            if used != before:
                took = (before ^ used).bit_count()
                struct.pack_into("<H", desc, 0x0C, word(desc, 0x0C, 2) - took)
                touched.append((group, bitmap, used, desc))
            if not left:
                return runs, touched
        return None

    def store(self, ino: int, raw: bytes, content: bytes) -> None:
        old = [*blocks_of(self, raw), *self.indexes(raw[0x28:0x64])]
        self.drop(number for number in old if number >= 0)
        count = -(-len(content) // self.size)
        runs = self.give(count) if count else []
        at = 0
        for start, length in runs:
            piece = content[at : at + length * self.size].ljust(
                length * self.size, b"\0"
            )
            self.data[start * self.size : (start + length) * self.size] = piece
            at += length * self.size
        self.map(ino, raw, runs, len(content))

    def sync(self, ino: int, node: squashfs.Node, path: str) -> None:
        raw = self.inode(ino)
        require(
            KINDS.get(word(raw, 0, 2) & 0xF000) is node.kind,
            f"/{path}: the rooted image makes it another kind of node",
        )
        if ino in self.seen:
            require(
                self.seen[ino] == node.content,
                f"/{path} is hard-linked to a file the rooted image changes",
            )
            return
        if node.kind is squashfs.Kind.FILE:
            self.seen[ino] = node.content
            if self.content(raw) != node.content:
                self.store(ino, raw, node.content)
                raw = self.inode(ino)
        self.meta(ino, raw, node)
        if node.kind is squashfs.Kind.DIR:
            held = self.children(raw)
            require(
                set(held) <= set(node.children),
                f"/{path}: the rooted image removes an entry, which this does not"
                " write",
            )
            for name, child in node.children.items():
                if name in held:
                    self.sync(held[name], child, f"{path}/{name}" if path else name)
                else:
                    self.create(ino, name, child, f"{path}/{name}" if path else name)


@dataclasses.dataclass
class Tree(squashfs.Node):
    image: bytes = b""


def backed(groups: int) -> frozenset[int]:
    found: set[int] = {1}
    for base in (3, 5, 7):
        power = base
        while power < groups:
            found.add(power)
            power *= base
    return frozenset(found)


def blocks_of(image: Image, raw: bytes) -> list[int]:
    found: list[int] = []
    for _, length, start in sorted(image.extents(raw[0x28:0x64])):
        found += range(start, start + length) if start >= 0 else [-1] * length
    return found


def entry(block: bytes | bytearray, pos: int) -> tuple[int, int, int, int]:
    child, rec_len, name_len, kind = ENTRY.unpack_from(block, pos)
    require(
        rec_len % 4 == 0
        and rec_len >= -(-(8 + name_len) // 4) * 4
        and pos + rec_len <= len(block),
        DAMAGED + "a directory entry differs",
    )
    return child, rec_len, name_len, kind


def extent_node(
    image: Image, chunk: list[tuple[int, bytes]], depth: int, *, root: bool
) -> bytes:
    out = bytearray(60 if root else image.size)
    EXTENT_HEADER.pack_into(
        out,
        0,
        TREE_MAGIC,
        len(chunk),
        INLINE if root else (image.size - 12) // 12,
        depth,
        0,
    )
    for index, (_, entry) in enumerate(chunk):
        out[12 + 12 * index : 24 + 12 * index] = entry
    return bytes(out)


def extent_tree(image: Editor, runs: list[tuple[int, int]]) -> tuple[int, bytes]:
    capacity, count, logical = (image.size - 12) // 12, 0, 0
    level = []
    for start, length in runs:
        packed = EXTENT_LEAF.pack(logical, length, start >> 32, start & 0xFFFFFFFF)
        level.append((logical, packed))
        logical += length
    depth = 0
    while True:
        chunks = [level[at : at + capacity] for at in range(0, len(level), capacity)]
        if len(level) <= INLINE:
            return count, extent_node(image, level, depth, root=True)
        require(depth < DEEPEST, "A file is too fragmented for its extent tree")
        upper = []
        for chunk in chunks:
            number = image.give(1)[0][0]
            image.put(number, extent_node(image, chunk, depth, root=False))
            count += 1
            packed = EXTENT_INDEX.pack(
                chunk[0][0], number & 0xFFFFFFFF, number >> 32, 0
            )
            upper.append((chunk[0][0], packed))
        level, depth = upper, depth + 1


def fit(image: Editor, physical: int, name: bytes, ino: int, kind: int) -> bool:
    need = -(-(8 + len(name)) // 4) * 4
    block = bytearray(image.block(physical))
    pos = 0
    while pos + 8 <= image.size:
        child, rec_len, name_len, kind_of = entry(block, pos)
        used = -(-(8 + name_len) // 4) * 4 if child else 0
        if rec_len - used >= need:
            if child:
                ENTRY.pack_into(block, pos, child, used, name_len, kind_of)
                pos += used
            ENTRY.pack_into(block, pos, ino, rec_len - used, len(name), kind)
            block[pos + 8 : pos + 8 + len(name)] = name
            image.put(physical, bytes(block))
            return True
        pos += rec_len
    return False


def listed(area: bytes, *, whole: bool = False) -> list[tuple[bytes, bytes]]:
    if word(area, 0, 4) != XATTR:
        require(not whole, DAMAGED + "an attribute block's magic differs")
        return []
    at, base = (XATTR_BLOCK, 0) if whole else (4, 4)
    found = []
    while at + 16 <= len(area) and area[at : at + 4] != b"\0\0\0\0":
        name_len, index = area[at], area[at + 1]
        value_at, size = word(area, at + 2, 2), word(area, at + 8, 4)
        prefix = [text for number, text in PREFIXES if number == index]
        require(
            len(prefix) == 1
            and word(area, at + 4, 4) == 0
            and base + value_at >= at + 16 + name_len
            and base + value_at + size <= len(area),
            DAMAGED + "an attribute differs",
        )
        found.append((
            prefix[0] + bytes(area[at + 16 : at + 16 + name_len]),
            bytes(area[base + value_at : base + value_at + size]),
        ))
        at += -(-(16 + name_len) // 4) * 4
    return found


def numbers(raw: bytes) -> tuple[int, int]:
    old, new = word(raw, 0x28, 4), word(raw, 0x2C, 4)
    if old:
        return (old >> 8) & 0xFF, old & 0xFF
    return (new >> 8) & 0xFFF, (new & 0xFF) | ((new >> 20) & 0xFFF) << 8


def prefix_of(name: bytes) -> tuple[int, bytes]:
    for number, text in PREFIXES:
        if name.startswith(text):
            return number, name[len(text) :]
    raise FatalError(
        message="An attribute's name has no prefix ext4 keeps: " + repr(name)
    )


def read(data: bytes) -> squashfs.Node:
    """Read an ext4 image as a tree.

    Returns:
        Its root directory, which holds the image it was read from until it is
        written.

    """
    return Tree(image=data, **vars(Image(data).node(ROOT)))


def runs(blocks: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for number in blocks:
        if runs and runs[-1][0] + runs[-1][1] == number:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((number, 1))
    return runs


def same(one: squashfs.Node, other: squashfs.Node, path: str = "") -> None:
    """Compare two trees read from ext4 images, node by node."""
    squashfs.same(one, other, path)


def word(raw: bytes | bytearray, at: int, size: int) -> int:
    return int.from_bytes(raw[at : at + size], "little")


def write(root: squashfs.Node) -> bytes:
    """Write a tree's changes back into the stock image it was read from.

    Returns:
        The stock image, at its own size, with every node that differs written into
        it.

    """
    require(
        isinstance(root, Tree) and bool(root.image),
        "This tree was not read from an ext4 image",
    )
    editor = Editor(bytearray(root.image))
    root.image = b""
    editor.sync(ROOT, root, "")
    editor.finish()
    return bytes(editor.data)
