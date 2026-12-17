from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
from typing import TYPE_CHECKING

from firebreak.ui import FatalError, passed, say

if TYPE_CHECKING:
    import pathlib

A_VOLUMES = ("system_a", "boot_a", "uboot_a")
B_VOLUMES = ("boot_b", "uboot_b")
BACKUP_VOLUMES = (*A_VOLUMES, *B_VOLUMES, "misc")
ERRORS = "/tmp/firebreak-stderr"  # ruff: ignore[hardcoded-temp-file]
FAILED = "ADB operation failed; inspect the device before retrying"
MAX_VOLUME = 512 * 1024 * 1024
MOUNT = "/mnt/firebreak"
REMOTE_HELPER = "/tmp/firebreak-ubivol"  # ruff: ignore[hardcoded-temp-file]
REMOTE_IMAGE = "/tmp/firebreak-image"  # ruff: ignore[hardcoded-temp-file]
REMOTE_RAW = "/tmp/firebreak-raw"  # ruff: ignore[hardcoded-temp-file]


class Recovery:
    backed_up: tuple[str, ...] = BACKUP_VOLUMES
    most = MAX_VOLUME

    def __init__(self, serial: str | None, *, product: str = "cannoli") -> None:
        require(
            serial is None or bool(re.fullmatch(r"[A-Za-z0-9_-]{4,64}", serial)),
            "Use the Echo's USB serial",
        )
        self.serial = serial
        self.adb = ["adb", *(["-s", serial] if serial else [])]
        self.product = product
        self.title = product.title()

    def backup(
        self, directory: pathlib.Path, volumes: dict[str, Volume], bundle: str
    ) -> dict:
        manifest_path = directory / "backup.json"
        if manifest_path.exists():
            say(text="Validating the existing backup before resuming")
            return load_backup(
                directory,
                self.serial,
                bundle,
                self.product,
                kind=type(self),
            )
        require(
            not directory.exists() or not any(directory.iterdir()),
            "Use a new backup directory; incomplete backup exists",
        )
        directory.mkdir(exist_ok=True, mode=0o700, parents=True)
        directory.chmod(0o700)
        report = {
            "bundle": bundle,
            "format": 1,
            "product": self.product,
            "serial": self.serial or "",
            "volumes": {},
        }
        for name in self.backed_up:
            volume = volumes[name]
            require(
                volume.used > 0 and not volume.updating,
                "Cannot back up an interrupted UBI update",
            )
            say(text=f"Backing up {name} to the host")
            path = directory / (name + ".bin")
            with path.open("xb") as target:
                path.chmod(0o600)
                result = subprocess.run(
                    [*self.adb, "exec-out", "cat " + volume.node],
                    check=False,
                    stderr=subprocess.PIPE,
                    stdout=target,
                    timeout=300,
                )
                target.flush()
                os.fsync(target.fileno())
            require(
                result.returncode == 0 and path.stat().st_size == volume.used,
                "Backup read failed or was truncated",
            )
            checksum = digest(path)
            require(checksum == self.remote_digest(volume), "Backup readback mismatch")
            report["volumes"][name] = {"sha256": checksum, "size": volume.used}
            passed(message=f"{name} backup verified")
        temporary = directory / "backup.partial"
        with temporary.open("x") as target:
            temporary.chmod(0o600)
            json.dump(report, target, indent=2)
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        temporary.replace(manifest_path)
        return report

    def check(self) -> None:
        require(
            self.command("get-state").strip() == b"recovery",
            f"Boot {self.title} slot B TWRP first",
        )
        require(
            self.shell("getprop ro.product.device") == self.product,
            f"Recovery is not {self.title}",
        )
        require(self.shell("id -u") == "0", "Recovery ADB is not root")
        require(
            "root=/dev/ram0" in self.shell("cat /proc/cmdline"),
            "Expected a recovery ramdisk",
        )
        require(
            self.shell("getprop ro.twrp.version") == "3.7.0_9-0",
            f"Unexpected {self.title} TWRP version",
        )

    def command(self, *arguments: str, timeout: int = 180) -> bytes:
        try:
            result = subprocess.run(
                [*self.adb, *arguments],
                capture_output=True,
                check=True,
                timeout=timeout,
            )
        except (subprocess.SubprocessError, OSError) as error:
            raise FatalError(message=f"{self.title} {FAILED}") from error
        return result.stdout

    # The start of a volume, as far as it is used, read straight off it.
    def head(self, volume: Volume, size: int) -> bytes:
        require(
            0 < size <= volume.used and not volume.updating,
            "Volume has no data to read",
        )
        found = self.command("exec-out", f"head -c {size} {volume.node}")
        require(len(found) == size, "Truncated UBI read")
        return found

    def push(self, path: pathlib.Path, remote: str) -> None:
        self.command("push", str(path), remote)
        words = self.shell("sha256sum " + shlex.quote(remote)).split()
        actual = words[0] if words else ""
        require(actual == digest(path), "ADB staging checksum mismatch")

    # Tells whether a raw MTD partition holds an image, as far as the image is long.
    # dump_image pads the rest of the partition's last erase block with zeros, so
    # only the image's own length is compared.
    def raw_carries(self, partition: str, image: pathlib.Path) -> bool:
        size = image.stat().st_size
        found = self.shell(
            f"dump_image {partition} {REMOTE_RAW}; "
            f"head -c {size} {REMOTE_RAW} | sha256sum"
        ).split()
        return bool(found) and found[0] == digest(image)

    # The first `size` bytes of a raw MTD partition, whole or not at all.
    def raw_head(self, partition: str, size: int) -> bytes:
        try:
            self.shell(f"rm -f {REMOTE_RAW}; dump_image {partition} {REMOTE_RAW}")
            found = self.command("exec-out", f"head -c {size} {REMOTE_RAW}")
            counted, _, hashed = self.shell(
                "set -o pipefail; "
                f"head -c {size} {REMOTE_RAW} | wc -c; "
                f"head -c {size} {REMOTE_RAW} | sha256sum"
            ).partition("\n")
            require(
                len(found) == size
                and counted.strip() == str(size)
                and hashed.split()[:1] == [hashlib.sha256(found).hexdigest()],
                "Truncated raw read: " + partition,
            )
            return found
        finally:
            self.shell(f"rm {REMOTE_RAW}; sync")

    # Has recovery mount the image it holds as SquashFS by the loop device, and read
    # files back: the Echo's own kernel parses what firebreak wrote, before a byte of
    # it is written to flash.
    #
    # Recovery's toybox 0.7.6 attaches the image and names the device in one call. Its
    # `-f` alone fails on every free device, and says so on stderr, which the shell
    # here does not see (2026-12-01, a Dot); the device it names lies under /dev/block.
    def readable(self, files: dict[str, bytes]) -> None:
        loop = self.shell(f"losetup -fsr {REMOTE_IMAGE}").strip()
        require(
            bool(re.fullmatch(r"/dev/(?:block/)?loop\d+", loop)),
            "Recovery gave no loop device for the image",
        )
        try:
            self.shell(f"mkdir -p {MOUNT}; mount -t squashfs -o ro {loop} {MOUNT}")
            for path, data in files.items():
                found = self.command("exec-out", "cat " + f"{MOUNT}/{path}")
                require(found == data, "The Echo's kernel reads " + path + " otherwise")
        finally:
            # Best effort, so that it never hides why the readback stopped; toybox's
            # loop device clears itself once unmounted, and then cannot be detached.
            self.shell(f"umount {MOUNT} 2>/dev/null || true; losetup -d {loop} || true")

    def remote_digest(self, volume: Volume, size: int | None = None) -> str:
        count = volume.used if size is None else size
        require(
            0 < count <= volume.used and not volume.updating,
            "Volume has no complete data to verify",
        )
        output = self.shell(
            "set -o pipefail; "
            f"head -c {count} {volume.node} | wc -c; "
            f"head -c {count} {volume.node} | sha256sum"
        )
        counted, found, hashed = output.partition("\n")
        require(found and counted.strip() == str(count), "Truncated UBI read")
        words = hashed.split()
        value = words[0] if words else ""
        require(bool(re.fullmatch(r"[a-f0-9]{64}", value)), "Invalid recovery checksum")
        return value

    def shell(self, command: str, timeout: int = 180) -> str:
        """Run a command in recovery's shell and give what it wrote to stdout.

        Returns:
            The command's output. A FatalError ends the run when the command fails,
            saying what it wrote to stderr, or when its answer is cut off.

        """
        marker = "FIREBREAK_" + secrets.token_hex(16)
        # What the command says on stderr follows the status, and a second marker
        # closes the answer: adb does not bring stderr to this computer by itself, and
        # two failures on a Dot (2026-12-01) went unexplained without it.
        wrapped = (
            "(set -e; "
            + command
            + ") 2>"
            + ERRORS
            + "; result=$?; printf '\\n"
            + marker
            + ':%s\\n\' "$result"; cat '
            + ERRORS
            + "; rm -f "
            + ERRORS
            + "; printf '\\n"
            + marker
            + "-end\\n'"
        )
        result = self.command("shell", wrapped, timeout=timeout)
        result = result.decode().replace("\r\n", "\n")
        body, found, answer = result.rpartition("\n" + marker + ":")
        status, _, errors = answer.partition("\n")
        errors, ended, trailing = errors.rpartition("\n" + marker + "-end\n")
        lines = (errors if errors.strip() else body).strip().splitlines()
        require(
            found and ended and not trailing.strip() and status.strip() == "0",
            "Recovery command failed or its response was truncated"
            + (f": {lines[-1][-200:]}" if lines else ""),
        )
        return body.strip()

    def stage_helper(self, helper: pathlib.Path) -> None:
        self.push(helper, REMOTE_HELPER)
        self.shell("chmod 700 /tmp/firebreak-ubivol")

    def unmounted(self, volumes: dict[str, Volume]) -> None:
        mounts = self.shell("cat /proc/mounts").splitlines()
        nodes = {v.node for v in volumes.values()}
        blocks = {n.replace("/dev/ubi", "/dev/ubiblock") for n in nodes}
        blocks |= {n.replace("/dev/ubi", "/dev/block/ubiblock") for n in nodes}
        names = {v.name for v in volumes.values()}
        for line in mounts:
            source = line.split()[0]
            require(
                source not in nodes | blocks and source.partition(":")[2] not in names,
                "A target UBI volume is mounted",
            )

    def volumes(self) -> dict[str, Volume]:
        raw = self.shell(
            "for p in /sys/class/ubi/ubi0_*; do [ -f $p/name ] || continue; "
            "echo ${p##*/}; "
            "for key in name data_bytes reserved_ebs usable_eb_size upd_marker; "
            "do cat $p/$key || exit 1; done; done"
        ).splitlines()
        require(len(raw) % 6 == 0 and bool(raw), "Incomplete UBI inventory")
        volumes = {}
        for index in range(0, len(raw), 6):
            node, name, used, blocks, leb, updating = raw[index : index + 6]
            require(bool(re.fullmatch(r"ubi0_\d+", node)), "Invalid UBI node")
            require(
                bool(re.fullmatch(r"[a-z0-9_]+", name)) and name not in volumes,
                "Ambiguous UBI volume",
            )
            require(
                all(v.isdecimal() for v in (used, blocks, leb, updating)),
                "Invalid UBI geometry",
            )
            capacity = int(blocks) * int(leb)
            require(
                0 < capacity <= MAX_VOLUME
                and 0 <= int(used) <= capacity
                and updating in {"0", "1"},
                "Invalid UBI size or update marker",
            )
            volumes[name] = Volume(
                name, "/dev/" + node, int(used), capacity, int(updating)
            )
        require(
            set(BACKUP_VOLUMES).issubset(volumes),
            f"Required {self.title} volumes are missing",
        )
        return volumes

    def write(
        self,
        volume: Volume,
        image: pathlib.Path,
        squashfs: dict[str, bytes] | None = None,
    ) -> None:
        """Write an image to a UBI volume and read it back.

        With `squashfs`, the files the image holds by path: recovery has its kernel
        read them first, from the image as it lies in recovery's memory.
        """
        require(
            0 < image.stat().st_size <= volume.capacity, "Image exceeds UBI capacity"
        )
        self.unmounted({volume.name: volume})
        self.push(image, REMOTE_IMAGE)
        if squashfs is not None:
            self.readable(squashfs)
        args = f"{volume.node} {volume.name} /tmp/firebreak-image"
        self.shell(REMOTE_HELPER + " check " + args)
        self.shell(REMOTE_HELPER + " write " + args)
        current = self.volumes()[volume.name]
        require(
            self.remote_digest(current, image.stat().st_size) == digest(image),
            "UBI readback mismatch",
        )
        self.shell("rm /tmp/firebreak-image; sync")

    def write_raw(self, partition: str, image: pathlib.Path) -> None:
        """Write an image to a raw MTD partition and read it back."""
        self.push(image, REMOTE_RAW)
        self.shell(f"flash_image {partition} {REMOTE_RAW}; sync")
        require(
            self.raw_carries(partition, image),
            "Raw partition readback mismatch: " + partition,
        )
        self.shell(f"rm {REMOTE_RAW}; sync")


@dataclasses.dataclass(frozen=True)
class Volume:
    name: str
    node: str
    used: int
    capacity: int
    updating: int


def digest(path: pathlib.Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def load_backup(
    directory: pathlib.Path,
    serial: str | None,
    bundle: str | None = None,
    product: str = "cannoli",
    *,
    kind: type[Recovery] = Recovery,
) -> dict:
    try:  # ruff: ignore[too-many-statements-in-try-clause]
        require(
            not directory.is_symlink() and not (directory / "backup.json").is_symlink(),
            "Backup paths must not be symlinks",
        )
        report = json.loads((directory / "backup.json").read_text())
        require(
            report["format"] == 1
            and report["product"] == product
            and (serial is None or report["serial"] in {serial, ""}),
            "Backup belongs to a different device",
        )
        require(
            bundle is None or same_unlock(report["bundle"], bundle),
            "Resume requires a backup made for this unlock, and this one was made for"
            " another: move its directory aside, and the run backs the Echo up as it"
            " finds it",
        )
        require(
            set(report["volumes"]) == set(kind.backed_up), "Backup volume set differs"
        )
        for name, saved in report["volumes"].items():
            path = directory / (name + ".bin")
            require(
                not path.is_symlink() and 0 < saved["size"] <= kind.most,
                "Invalid backup file",
            )
            require(
                path.stat().st_size == saved["size"]
                and digest(path) == saved["sha256"],
                "Backup checksum or size mismatch",
            )
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise FatalError(
            message=f"Invalid or incomplete {product.title()} backup"
        ) from error
    return report


def require(condition: bool, message: str) -> None:  # ruff: ignore[boolean-type-hint-positional-argument]
    if not condition:
        raise FatalError(message=message)


# The label a backup is kept under names its unlock and, after a space, the recovery
# release it was made under. The backup is of the Echo's own volumes whichever release
# read them, so one made under another release is gone on from: the unlock alone has to
# be the same.
def same_unlock(kept: object, label: str) -> bool:
    return isinstance(kept, str) and kept.partition(" ")[0] == label.partition(" ")[0]
