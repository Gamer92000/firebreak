#!/bin/bash
# Makes the reference images tests/conftest.py holds (EXT4_REFERENCE and EXT4_STOCK_BLOCK_REFERENCE, base85 of zlib), inside a root-mapped namespace with a tmpfs:
#   unshare --user --map-root-user --mount tests/ext4_fixture.sh <empty dir> tests/fixture.ext4 tests/fixture-4k.ext4
# A tree with every shape the editor reads and writes,
# then images of it with the host's mke2fs (the reference writer) at the stock Laser image's features, each made to give the same bytes on a second run:
# one with 1 KiB blocks, so that a file's extents, a directory's blocks and an extent tree's depth come cheaply, and one with the stock image's 4 KiB blocks, in a last group the blocks do not fill.
set -eu
T=$1
mount -t tmpfs none "$T" || true
mkdir -p "$T/src/dir" "$T/src/wide" "$T/src/swiss" "$T/src/emptydir"
cd "$T/src"
printf 'tiny\n' > tiny.txt
: > empty
python3 -c "import random; random.seed(8349); import sys; sys.stdout.buffer.write(random.randbytes(4096))" > random.bin
python3 - <<'PY'
import random
random.seed(8349)
open("big.txt", "wb").write(b"the quick brown fox jumps over the lazy dog\n" * 2439)   # 104877 bytes: 103 blocks
with open("holed.bin", "wb") as holed:                                           # a hole in the middle
    holed.write(b"x" * 4096)
    holed.seek(12288)
    holed.write(b"y" * 4096)
PY
printf 'set-uid\n' > suid.bin
chmod 4750 suid.bin
ln -s tiny.txt link
ln -s dir/deep/inside.txt long.link
ln -s dir/deep/inside.txt-that-takes-more-than-the-sixty-bytes-an-inode-keeps slow.link   # a symlink with blocks
ln tiny.txt hard
mkfifo fifo
for i in $(seq -w 120); do printf '%s\n' "$i" > "dir/f$i"; done              # 121 entries: three 1 KiB blocks
for i in $(seq -w 300); do printf '%s\n' "$i" > "wide/name-of-a-file-that-is-long-$i"; done   # over five blocks
mkdir dir/deep
printf 'inside\n' > dir/deep/inside.txt
head -c 2048 /dev/zero > zeros.bin                                           # one hole, no extent at all
for i in $(seq -w 400); do printf 'block %s of swiss cheese\n' "$i" > "swiss/b$i"; truncate -s 1024 "swiss/b$i"; done   # a block each, with zeros after its text
for i in $(seq -w 2 2 400); do rm "swiss/b$i"; done                          # every other block free: fragments
setfattr -n security.selinux -v 'u:object_r:system_file:s0' tiny.txt
setfattr -n security.selinux -v 'u:object_r:rootfs:s0' big.txt
setfattr -n security.selinux -v 'u:object_r:system_file:s0' dir
setfattr -n security.selinux -v 'u:object_r:rootfs:s0' random.bin
setfattr -n security.capability -v 0x0100000200008000000000000000000000000000 suid.bin   # a capability in its inode
setfattr -n user.a -v "$(head -c 60 /dev/zero | tr '\0' a)" random.bin
setfattr -n user.b -v "$(head -c 60 /dev/zero | tr '\0' b)" random.bin   # attributes in a block of their own
FEATURES=has_journal,ext_attr,resize_inode,filetype,extent,sparse_super,large_file,uninit_bg,dir_nlink,^dir_index,^metadata_csum,^64bit,^flex_bg,^huge_file,^extra_isize,^orphan_file
mke2fs -q -F -t ext4 -b 1024 -g 512 -I 256 -N 2048 -U 1c1b5d5e-4b7c-4f8a-9a1b-2f6f0f5a7c1d -L / -O "$FEATURES" -d "$T/src" "$2" 4096
mke2fs -q -F -t ext4 -b 4096 -g 512 -I 256 -N 2048 -U 1c1b5d5e-4b7c-4f8a-9a1b-2f6f0f5a7c1d -L / -O "$FEATURES" -d "$T/src" "$3" 4000
# The times mke2fs stamps from the clock, in each superblock and each inode, set to one fixed time.
python3 - "$2" "$3" <<'PY'
import struct, sys
STAMP = 1793064334
for path in sys.argv[1:]:
    with open(path, "r+b") as image:
        data = bytearray(image.read())
        step = 1024 << struct.unpack_from("<I", data, 1024 + 0x18)[0]
        first = struct.unpack_from("<I", data, 1024 + 0x14)[0]
        blocks = struct.unpack_from("<I", data, 1024 + 0x04)[0]
        per_group = struct.unpack_from("<I", data, 1024 + 0x20)[0]
        per_group_inodes = struct.unpack_from("<I", data, 1024 + 0x28)[0]
        inode_size = struct.unpack_from("<H", data, 1024 + 0x58)[0]
        gdt = (first + 1) * step
        desc_size = struct.unpack_from("<H", data, 1024 + 0xFE)[0] or 32
        groups = -(-(blocks - first) // per_group)
        backed = {1} | {base**power for base in (3, 5, 7) for power in range(1, 40)}
        for at in (0x2C, 0x30, 0x40, 0x108):
            struct.pack_into("<I", data, 1024 + at, STAMP)
        data[1024 + 0xEC : 1024 + 0xFC] = bytes(range(16))
        for group in range(groups):
            if group in backed:
                at = (first + group * per_group) * step
                data[at : at + 1024] = data[1024:2048]
            desc = gdt + desc_size * group
            if data[desc + 0x12] & 1:
                continue
            bitmap = struct.unpack_from("<I", data, desc + 4)[0] * step
            table = struct.unpack_from("<I", data, desc + 8)[0]
            used = int.from_bytes(data[bitmap : bitmap + step], "little")
            for ino in range(per_group_inodes):
                at = table * step + ino * inode_size
                if not used >> ino & 1:
                    continue
                for field in (0x08, 0x0C, 0x10, 0x90):
                    struct.pack_into("<I", data, at + field, STAMP)
                for field in (0x84, 0x88, 0x8C, 0x94):
                    struct.pack_into("<I", data, at + field, 0)
        image.seek(0)
        image.write(data)
PY
e2fsck -fn "$2"
e2fsck -fn "$3"
