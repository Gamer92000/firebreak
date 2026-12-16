"""Exercise firebreak/ext4.py against a real ext4 built with mke2fs.

The fixture uses the feature set the Laser system image has (4K blocks, extents,
uninit_bg crc16 group checksums, no dir_index, no metadata_csum, no 64bit). The
test overwrites, grows and adds files and a directory, then checks the group
checksums and that e2fsck finds the image clean. It skips where mke2fs / e2fsck
are not on PATH, so it adds nothing to a host that lacks e2fsprogs.
"""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from firebreak.ext4 import Ext4

LABEL = b"u:object_r:system_file:s0\x00"
pytestmark = pytest.mark.skipif(
    not (shutil.which("mke2fs") and shutil.which("e2fsck")),
    reason="mke2fs / e2fsck not available",
)


def _fixture(tmp_path):
    tree = tmp_path / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "small.txt").write_bytes(b"x" * 2000)
    (tree / "grow.txt").write_bytes(b"y" * 100)
    (tree / "sub" / "keep.txt").write_bytes(b"z" * 50)
    img = tmp_path / "fs.img"
    subprocess.run(
        ["mke2fs", "-q", "-F", "-t", "ext4", "-b", "4096", "-I", "256",
         "-O", "extent,uninit_bg,^dir_index,^metadata_csum,^64bit",
         "-d", str(tree), str(img), "16384"],
        check=True,
    )
    return img


def _fsck_clean(img) -> bool:
    return subprocess.run(["e2fsck", "-fn", str(img)]).returncode == 0


def test_build_matches_a_mounted_edit(tmp_path):
    img = _fixture(tmp_path)
    assert _fsck_clean(img)

    big = bytes(range(256)) * 80  # 20480 bytes, several blocks
    fs = Ext4(str(img))
    fs.grow_or_replace_file(fs.resolve("/small.txt"), b"hello")       # shrink
    fs.grow_or_replace_file(fs.resolve("/grow.txt"), big)             # grow
    new_ino = fs.make_file(fs.resolve("/"), "new.bin", big * 3, selinux=LABEL)
    d = fs.make_dir(fs.resolve("/"), "newdir", selinux=LABEL)
    fs.make_file(d, "inside.txt", b"inside", selinux=LABEL)
    ok, bad = fs.verify_all_csums()
    fs.close()

    assert bad == 0 and ok > 0
    assert _fsck_clean(img)

    check = Ext4(str(img), readonly=True)
    assert check.read_file(check.resolve("/small.txt")) == b"hello"
    assert check.read_file(check.resolve("/grow.txt")) == big
    assert check.read_file(check.resolve("/new.bin")) == big * 3
    assert check.get_selinux(new_ino) == LABEL
    assert check.read_file(check.resolve("/newdir/inside.txt")) == b"inside"
    assert check.read_file(check.resolve("/sub/keep.txt")) == b"z" * 50  # untouched
    check.close()


def test_rejects_unsupported_feature(tmp_path):
    tree = tmp_path / "t"
    tree.mkdir()
    (tree / "f").write_bytes(b"a")
    img = tmp_path / "md.img"
    subprocess.run(
        ["mke2fs", "-q", "-F", "-t", "ext4", "-b", "4096",
         "-O", "extent,metadata_csum", "-d", str(tree), str(img), "16384"],
        check=True,
    )
    with pytest.raises(Exception):
        Ext4(str(img))
