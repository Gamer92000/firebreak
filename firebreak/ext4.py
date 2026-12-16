"""A pure-Python reader and in-place writer for the Laser system image's ext4.

The Laser route writes a read-write ext4 and has no TWRP to offload Linux work
to, so the rooted image must be produced on the host. laser-os-builder does that
today by loop-mounting the image (sudo) and running ARM magiskpolicy under qemu.
This module is the portable alternative: it edits the stock image in place --
overwrite, grow, and add files and directories, with SELinux labels written as
in-inode security.selinux xattrs -- so unchanged files keep their labels and
capabilities untouched.

It targets the feature set the Laser image actually uses (4K blocks, extents,
linear directories, GDT_CSUM/uninit_bg crc16 group checksums) and refuses an
image with dir_index, metadata_csum or 64bit, rather than corrupt it. It is the
ext4 analogue of firebreak/squashfs.py; nothing calls it yet.
"""
from __future__ import annotations

import struct

from firebreak.ubi import require

ROOT_INO = 2
EXT4_EXTENTS_FL = 0x80000
EH_MAGIC = 0xF30A
XATTR_MAGIC = 0xEA020000
BG_INODE_UNINIT = 0x1
BG_BLOCK_UNINIT = 0x2
FT_FILE = 1
FT_DIR = 2
_CRC16_POLY = 0xA001


def crc16(crc: int, data: bytes) -> int:
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ _CRC16_POLY if crc & 1 else crc >> 1
    return crc & 0xFFFF


class Ext4:
    def __init__(self, path: str, readonly: bool = False):
        self.f = open(path, "rb" if readonly else "r+b")
        sb = self._read(1024, 1024)
        (self.inodes_count,) = struct.unpack_from("<I", sb, 0)
        (self.blocks_count,) = struct.unpack_from("<I", sb, 4)
        (self.first_data_block,) = struct.unpack_from("<I", sb, 20)
        (log_bs,) = struct.unpack_from("<I", sb, 24)
        self.block_size = 1024 << log_bs
        (self.blocks_per_group,) = struct.unpack_from("<I", sb, 32)
        (self.inodes_per_group,) = struct.unpack_from("<I", sb, 40)
        (magic,) = struct.unpack_from("<H", sb, 56)
        require(magic == 0xEF53, "not an ext filesystem")
        (self.first_ino,) = struct.unpack_from("<I", sb, 84)
        (self.inode_size,) = struct.unpack_from("<H", sb, 88)
        (compat,) = struct.unpack_from("<I", sb, 92)
        (incompat,) = struct.unpack_from("<I", sb, 96)
        (ro_compat,) = struct.unpack_from("<I", sb, 100)
        require(incompat & 0x40, "ext4 without extents is not supported")
        require(not incompat & 0x80, "64bit ext4 is not supported")
        require(not ro_compat & 0x400, "metadata_csum ext4 is not supported")
        require(not compat & 0x20, "dir_index (htree) ext4 is not supported")
        self.gdt_csum = bool(ro_compat & 0x10)
        self.uuid = sb[104:120]
        self.desc_size = 32
        self.gdt_block = self.first_data_block + 1
        self.group_count = (
            self.blocks_count - self.first_data_block + self.blocks_per_group - 1
        ) // self.blocks_per_group

    def _read(self, off: int, n: int) -> bytes:
        self.f.seek(off)
        return self.f.read(n)

    def _write(self, off: int, data: bytes) -> None:
        self.f.seek(off)
        self.f.write(data)

    def read_block(self, blk: int) -> bytes:
        return self._read(blk * self.block_size, self.block_size)

    def write_block(self, blk: int, data: bytes) -> None:
        require(len(data) == self.block_size, "block writes are whole-block")
        self._write(blk * self.block_size, data)

    def sb_free_blocks(self, delta: int = 0) -> int:
        (v,) = struct.unpack_from("<I", self._read(1036, 4), 0)
        if delta:
            self._write(1036, struct.pack("<I", v + delta))
        return v

    def sb_free_inodes(self, delta: int = 0) -> int:
        (v,) = struct.unpack_from("<I", self._read(1040, 4), 0)
        if delta:
            self._write(1040, struct.pack("<I", v + delta))
        return v

    def _gd_offset(self, group: int) -> int:
        return self.gdt_block * self.block_size + group * self.desc_size

    def gd(self, group: int) -> bytearray:
        return bytearray(self._read(self._gd_offset(group), self.desc_size))

    def _gd_csum(self, group: int, desc: bytes) -> int:
        c = crc16(0xFFFF, self.uuid)
        c = crc16(c, struct.pack("<I", group))
        return crc16(c, desc[0:0x1E])

    def write_gd(self, group: int, desc: bytearray) -> None:
        if self.gdt_csum:
            struct.pack_into("<H", desc, 0x1E, self._gd_csum(group, bytes(desc)))
        self._write(self._gd_offset(group), bytes(desc))

    def verify_all_csums(self) -> tuple[int, int]:
        ok = bad = 0
        for g in range(self.group_count):
            desc = self.gd(g)
            (stored,) = struct.unpack_from("<H", desc, 0x1E)
            if stored == self._gd_csum(g, bytes(desc)):
                ok += 1
            else:
                bad += 1
        return ok, bad

    def _inode_offset(self, ino: int) -> int:
        group = (ino - 1) // self.inodes_per_group
        index = (ino - 1) % self.inodes_per_group
        (itable,) = struct.unpack_from("<I", self.gd(group), 8)
        return itable * self.block_size + index * self.inode_size

    def read_inode(self, ino: int) -> bytes:
        return self._read(self._inode_offset(ino), self.inode_size)

    def write_inode(self, ino: int, raw: bytes) -> None:
        require(len(raw) == self.inode_size, "inode writes are whole-inode")
        self._write(self._inode_offset(ino), raw)

    def inode_size_bytes(self, raw: bytes) -> int:
        (lo,) = struct.unpack_from("<I", raw, 4)
        (hi,) = struct.unpack_from("<I", raw, 108)
        return (hi << 32) | lo

    def imode(self, raw: bytes) -> int:
        return struct.unpack_from("<H", raw, 0)[0]

    def set_inode_size(self, ino: int, size: int) -> None:
        off = self._inode_offset(ino)
        self._write(off + 4, struct.pack("<I", size & 0xFFFFFFFF))
        self._write(off + 108, struct.pack("<I", size >> 32))

    def _extents(self, node: bytes) -> list[tuple[int, int, int]]:
        magic, entries, _max, depth = struct.unpack_from("<HHHH", node, 0)
        require(magic == EH_MAGIC, "not an extent node")
        out: list[tuple[int, int, int]] = []
        for i in range(entries):
            rec = node[12 + i * 12 : 24 + i * 12]
            if depth == 0:
                ee_block, ee_len, hi, lo = struct.unpack("<IHHI", rec)
                out.append((ee_block, ee_len, (hi << 32) | lo))
            else:
                _ei_block, leaf_lo, leaf_hi, _ = struct.unpack("<IIHH", rec)
                out.extend(self._extents(self.read_block((leaf_hi << 32) | leaf_lo)))
        return out

    def file_blocks(self, raw_inode: bytes) -> list[int]:
        (flags,) = struct.unpack_from("<I", raw_inode, 32)
        require(flags & EXT4_EXTENTS_FL, "only extent-mapped inodes are supported")
        mapped: dict[int, int] = {}
        for logical, length, phys in self._extents(raw_inode[40:100]):
            for k in range(length):
                mapped[logical + k] = phys + k
        return [mapped[i] for i in range(len(mapped))]

    def read_file(self, ino: int) -> bytes:
        raw = self.read_inode(ino)
        return b"".join(self.read_block(b) for b in self.file_blocks(raw))[
            : self.inode_size_bytes(raw)
        ]

    def _group_flags(self, group: int) -> int:
        (v,) = struct.unpack_from("<H", self.gd(group), 0x12)
        return v

    def _group_blocks(self, group: int) -> int:
        start = self.first_data_block + group * self.blocks_per_group
        return min(self.blocks_per_group, self.blocks_count - start)

    def alloc_run(self, n: int) -> tuple[int, int]:
        for g in range(self.group_count):
            if self._group_flags(g) & BG_BLOCK_UNINIT:
                continue
            (bm_blk,) = struct.unpack_from("<I", self.gd(g), 0)
            bm = bytearray(self.read_block(bm_blk))
            run = 0
            start = -1
            for i in range(self._group_blocks(g)):
                if (bm[i >> 3] >> (i & 7)) & 1:
                    run, start = 0, -1
                    continue
                start = i if run == 0 else start
                run += 1
                if run == n:
                    for k in range(start, start + n):
                        bm[k >> 3] |= 1 << (k & 7)
                    self.write_block(bm_blk, bytes(bm))
                    desc = self.gd(g)
                    (fb,) = struct.unpack_from("<H", desc, 0x0C)
                    struct.pack_into("<H", desc, 0x0C, fb - n)
                    self.write_gd(g, desc)
                    self.sb_free_blocks(-n)
                    base = self.first_data_block + g * self.blocks_per_group
                    return base + start, n
        raise RuntimeError(f"no contiguous run of {n} free blocks in an initialized group")

    def free_blocks(self, blocks: list[int]) -> None:
        by_group: dict[int, list[int]] = {}
        for b in blocks:
            g = (b - self.first_data_block) // self.blocks_per_group
            by_group.setdefault(g, []).append(b)
        for g, blks in by_group.items():
            (bm_blk,) = struct.unpack_from("<I", self.gd(g), 0)
            bm = bytearray(self.read_block(bm_blk))
            for b in blks:
                i = (b - self.first_data_block) - g * self.blocks_per_group
                bm[i >> 3] &= ~(1 << (i & 7)) & 0xFF
            self.write_block(bm_blk, bytes(bm))
            desc = self.gd(g)
            (fb,) = struct.unpack_from("<H", desc, 0x0C)
            struct.pack_into("<H", desc, 0x0C, fb + len(blks))
            self.write_gd(g, desc)
            self.sb_free_blocks(len(blks))

    def alloc_inode(self, is_dir: bool = False) -> int:
        for g in range(self.group_count):
            if self._group_flags(g) & BG_INODE_UNINIT:
                continue
            desc = self.gd(g)
            (free_i,) = struct.unpack_from("<H", desc, 0x0E)
            if free_i == 0:
                continue
            (bm_blk,) = struct.unpack_from("<I", desc, 4)
            bm = bytearray(self.read_block(bm_blk))
            for i in range(self.inodes_per_group):
                ino = g * self.inodes_per_group + i + 1
                if (bm[i >> 3] >> (i & 7)) & 1 or ino < self.first_ino:
                    continue
                bm[i >> 3] |= 1 << (i & 7)
                self.write_block(bm_blk, bytes(bm))
                struct.pack_into("<H", desc, 0x0E, free_i - 1)
                struct.pack_into("<H", desc, 0x1C, 0)
                if is_dir:
                    (ud,) = struct.unpack_from("<H", desc, 0x10)
                    struct.pack_into("<H", desc, 0x10, ud + 1)
                self.write_gd(g, desc)
                self.sb_free_inodes(-1)
                self.write_inode(ino, b"\x00" * self.inode_size)
                return ino
        raise RuntimeError("no free inode in an initialized group")

    def _leaf_capacity(self) -> int:
        return (self.block_size - 12) // 12

    def set_extents(self, ino: int, runs: list[tuple[int, int]], size: int) -> None:
        data_blocks = sum(length for _s, length in runs)
        meta_blocks = 0
        node = bytearray(60)
        if len(runs) <= 4:
            struct.pack_into("<HHHHI", node, 0, EH_MAGIC, len(runs), 4, 0, 0)
            logical = 0
            for i, (start, length) in enumerate(runs):
                struct.pack_into("<IHHI", node, 12 + i * 12, logical, length,
                                 (start >> 32) & 0xFFFF, start & 0xFFFFFFFF)
                logical += length
        else:
            require(len(runs) <= self._leaf_capacity(), "too fragmented for one leaf")
            leaf_blk, _ = self.alloc_run(1)
            meta_blocks = 1
            leaf = bytearray(self.block_size)
            struct.pack_into("<HHHHI", leaf, 0, EH_MAGIC, len(runs), self._leaf_capacity(), 0, 0)
            logical = 0
            for i, (start, length) in enumerate(runs):
                struct.pack_into("<IHHI", leaf, 12 + i * 12, logical, length,
                                 (start >> 32) & 0xFFFF, start & 0xFFFFFFFF)
                logical += length
            self.write_block(leaf_blk, bytes(leaf))
            struct.pack_into("<HHHHI", node, 0, EH_MAGIC, 1, 4, 1, 0)
            struct.pack_into("<IIHH", node, 12, 0, leaf_blk & 0xFFFFFFFF,
                             (leaf_blk >> 32) & 0xFFFF, 0)
        off = self._inode_offset(ino)
        self._write(off + 40, bytes(node))
        self.set_inode_size(ino, size)
        self._write(off + 28, struct.pack("<I", (data_blocks + meta_blocks) * (self.block_size // 512)))

    def _alloc_runs_for(self, nblocks: int) -> list[tuple[int, int]]:
        runs: list[tuple[int, int]] = []
        remaining = nblocks
        while remaining:
            take = remaining
            while take:
                try:
                    start, got = self.alloc_run(take)
                    runs.append((start, got))
                    remaining -= got
                    break
                except RuntimeError:
                    take //= 2
                    if take == 0:
                        raise
            require(len(runs) <= self._leaf_capacity(), "fragmentation exceeds one extent leaf")
        return runs

    def write_file_data(self, ino: int, content: bytes) -> None:
        nblocks = (len(content) + self.block_size - 1) // self.block_size
        runs = self._alloc_runs_for(nblocks)
        padded = content + b"\x00" * (nblocks * self.block_size - len(content))
        logical = 0
        for start, length in runs:
            for k in range(length):
                blk_logical = logical + k
                self.write_block(start + k, padded[blk_logical * self.block_size : (blk_logical + 1) * self.block_size])
            logical += length
        self.set_extents(ino, runs, len(content))

    def grow_or_replace_file(self, ino: int, content: bytes) -> None:
        self.free_blocks(self.file_blocks(self.read_inode(ino)))
        self.write_file_data(ino, content)

    def set_selinux(self, ino: int, label: bytes) -> None:
        raw = bytearray(self.read_inode(ino))
        (extra,) = struct.unpack_from("<H", raw, 128)
        base = 128 + extra
        name = b"selinux"
        entry_size = (16 + len(name) + 3) & ~3
        val_pad = (len(label) + 3) & ~3
        require(4 + entry_size + 4 + val_pad <= self.inode_size - base, "xattr does not fit in the inode body")
        for i in range(base, self.inode_size):
            raw[i] = 0
        struct.pack_into("<I", raw, base, XATTR_MAGIC)
        ifirst = base + 4
        val_pos = self.inode_size - val_pad
        struct.pack_into("<BBHIII", raw, ifirst, len(name), 6, val_pos - ifirst, 0, len(label), 0)
        raw[ifirst + 16 : ifirst + 16 + len(name)] = name
        raw[val_pos : val_pos + len(label)] = label
        struct.pack_into("<I", raw, 104, 0)
        self.write_inode(ino, bytes(raw))

    def get_selinux(self, ino: int) -> bytes | None:
        raw = self.read_inode(ino)
        (extra,) = struct.unpack_from("<H", raw, 128)
        base = 128 + extra
        if struct.unpack_from("<I", raw, base)[0] != XATTR_MAGIC:
            return None
        pos = base + 4
        while pos + 16 <= self.inode_size:
            name_len, name_index, value_offs, _inum, value_size, _hash = struct.unpack_from("<BBHIII", raw, pos)
            if name_len == 0 and name_index == 0:
                break
            if name_index == 6 and raw[pos + 16 : pos + 16 + name_len] == b"selinux":
                vstart = base + 4 + value_offs
                return bytes(raw[vstart : vstart + value_size])
            pos += (16 + name_len + 3) & ~3
        return None

    def _dir_entries(self, data: bytes) -> list[tuple[int, int, int, int, bytes]]:
        out = []
        pos = 0
        while pos < len(data):
            child, rec_len, name_len, _ftype = struct.unpack_from("<IHBB", data, pos)
            if rec_len == 0:
                break
            out.append((pos, child, rec_len, name_len, data[pos + 8 : pos + 8 + name_len]))
            pos += rec_len
        return out

    @staticmethod
    def _dirent_need(name_len: int) -> int:
        return (8 + name_len + 3) & ~3

    def add_dirent(self, dir_ino: int, name: str, child_ino: int, ftype: int) -> None:
        nb = name.encode()
        need = self._dirent_need(len(nb))
        bs = self.block_size
        for blk in self.file_blocks(self.read_inode(dir_ino)):
            data = bytearray(self.read_block(blk))
            pos = 0
            while pos < bs:
                child, rec_len, name_len, ftype0 = struct.unpack_from("<IHBB", data, pos)
                if rec_len == 0:
                    break
                used = self._dirent_need(name_len) if child != 0 else 0
                if rec_len - used >= need:
                    new_pos = pos + used
                    if child != 0:
                        struct.pack_into("<IHBB", data, pos, child, used, name_len, ftype0)
                    struct.pack_into("<IHBB", data, new_pos, child_ino, rec_len - used, len(nb), ftype)
                    data[new_pos + 8 : new_pos + 8 + len(nb)] = nb
                    self.write_block(blk, bytes(data))
                    return
                pos += rec_len
        start, _ = self.alloc_run(1)
        block = bytearray(bs)
        struct.pack_into("<IHBB", block, 0, child_ino, bs, len(nb), ftype)
        block[8 : 8 + len(nb)] = nb
        self.write_block(start, bytes(block))
        raw = self.read_inode(dir_ino)
        runs = [(phys, length) for _lg, length, phys in self._extents(raw[40:100])]
        if runs and runs[-1][0] + runs[-1][1] == start:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((start, 1))
        self.set_extents(dir_ino, runs, self.inode_size_bytes(raw) + bs)

    def _init_inode(self, ino: int, mode: int, size: int, links: int, runs: list[tuple[int, int]]) -> None:
        raw = bytearray(self.inode_size)
        struct.pack_into("<H", raw, 0, mode)
        struct.pack_into("<I", raw, 4, size & 0xFFFFFFFF)
        struct.pack_into("<H", raw, 26, links)
        struct.pack_into("<I", raw, 32, EXT4_EXTENTS_FL)
        if self.inode_size > 128:
            struct.pack_into("<H", raw, 128, 32)
        self.write_inode(ino, bytes(raw))
        self.set_extents(ino, runs, size)

    def _bump_links(self, ino: int, delta: int) -> None:
        off = self._inode_offset(ino)
        (lc,) = struct.unpack_from("<H", self._read(off + 26, 2), 0)
        self._write(off + 26, struct.pack("<H", lc + delta))

    def make_dir(self, parent_ino: int, name: str, mode: int = 0o40755, selinux: bytes | None = None) -> int:
        ino = self.alloc_inode(is_dir=True)
        start, _ = self.alloc_run(1)
        bs = self.block_size
        block = bytearray(bs)
        rl1 = self._dirent_need(1)
        struct.pack_into("<IHBB", block, 0, ino, rl1, 1, FT_DIR)
        block[8:9] = b"."
        struct.pack_into("<IHBB", block, rl1, parent_ino, bs - rl1, 2, FT_DIR)
        block[rl1 + 8 : rl1 + 10] = b".."
        self.write_block(start, bytes(block))
        self._init_inode(ino, mode, bs, 2, [(start, 1)])
        if selinux:
            self.set_selinux(ino, selinux)
        self.add_dirent(parent_ino, name, ino, FT_DIR)
        self._bump_links(parent_ino, +1)
        return ino

    def make_file(self, parent_ino: int, name: str, content: bytes, mode: int = 0o100644, selinux: bytes | None = None) -> int:
        ino = self.alloc_inode(is_dir=False)
        self._init_inode(ino, mode, 0, 1, [])
        if content:
            self.write_file_data(ino, content)
        if selinux:
            self.set_selinux(ino, selinux)
        self.add_dirent(parent_ino, name, ino, FT_FILE)
        return ino

    def listdir(self, ino: int) -> dict[str, int]:
        entries: dict[str, int] = {}
        for blk in self.file_blocks(self.read_inode(ino)):
            for _pos, child, _rl, nl, nm in self._dir_entries(self.read_block(blk)):
                if child != 0 and nl:
                    entries[nm.decode("latin-1")] = child
        return entries

    def resolve(self, path: str) -> int:
        ino = ROOT_INO
        for part in path.strip("/").split("/"):
            if part:
                ino = self.listdir(ino)[part]
        return ino

    def walkpaths(self, start: str = "/") -> list[tuple[str, int, int]]:
        base = "" if start == "/" else start.rstrip("/")
        out: list[tuple[str, int, int]] = []

        def rec(ino: int, path: str) -> None:
            for name, child in sorted(self.listdir(ino).items()):
                if name in (".", ".."):
                    continue
                m = self.imode(self.read_inode(child))
                p = path + "/" + name
                out.append((p, child, m))
                if (m & 0xF000) == 0x4000:
                    rec(child, p)

        rec(self.resolve(start), base)
        return out

    def close(self) -> None:
        self.f.flush()
        self.f.close()
