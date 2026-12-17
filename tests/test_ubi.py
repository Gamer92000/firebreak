from __future__ import annotations

import hashlib
import json
import os
import subprocess
import types
from typing import TYPE_CHECKING

import pytest

from firebreak import ubi
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

SERIAL = "TEST1234"


@pytest.fixture
def recovery() -> ubi.Recovery:
    return ubi.Recovery(SERIAL)


@pytest.fixture
def saved(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    def read(*_args: object, **kwargs: object) -> types.SimpleNamespace:
        kwargs["stdout"].write(b"data")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", read)
    monkeypatch.setattr(
        recovery, "remote_digest", lambda _: hashlib.sha256(b"data").hexdigest()
    )
    directory = tmp_path / "backup"
    recovery.backup(directory, inventory(), "bundle-hash")
    return directory


def inventory() -> dict[str, ubi.Volume]:
    return {
        name: ubi.Volume(name, f"/dev/ubi0_{i}", 4, 100, 0)
        for i, name in enumerate(ubi.BACKUP_VOLUMES)
    }


# A recovery whose loop device is /dev/block/loop3, answering what it was asked.
def listening(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[str], dict[str, bytes]]:
    calls: list[str] = []
    held: dict[str, bytes] = {}
    monkeypatch.setattr(recovery, "push", lambda _path, remote: calls.append(remote))
    monkeypatch.setattr(
        recovery,
        "shell",
        lambda command: (
            calls.append(command)
            or (
                "/dev/block/loop3"
                if command == "losetup -fsr /tmp/firebreak-image"
                else ""
            )
        ),
    )
    monkeypatch.setattr(
        recovery,
        "command",
        lambda *arguments: (
            calls.append(arguments[-1])
            or held.get(arguments[-1].removeprefix("cat " + ubi.MOUNT + "/"), b"")
        ),
    )
    return calls, held


def test_a_backup_made_under_another_recovery_release_is_gone_on_from(
    recovery: ubi.Recovery, saved: pathlib.Path
) -> None:
    # A release changes the recovery archive the label ends with; the volumes the
    # backup holds are the Echo's own whichever release read them.
    path = saved / "backup.json"
    report = json.loads(path.read_text())
    for kept in ("bl2-cannoli-v1.0.0 ", "bl2-cannoli-v1.0.0 413166233500"):
        report["bundle"] = kept
        path.write_text(json.dumps(report))
        said = recovery.backup(saved, inventory(), "bl2-cannoli-v1.0.0 f3fbb360f5f4")
        assert said == report
    for kept in ("preloader-laser-v1.0.0 413166233500", "OTHER", ["bl2-cannoli"]):
        report["bundle"] = kept
        path.write_text(json.dumps(report))
        with pytest.raises(FatalError, match="made for another"):
            recovery.backup(saved, inventory(), "bl2-cannoli-v1.0.0 f3fbb360f5f4")


def test_adb_serial_and_command_failure(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def command(args: object, **_kwargs: object) -> types.SimpleNamespace:
        calls.append(args)
        return types.SimpleNamespace(stdout=b"recovery")

    monkeypatch.setattr(subprocess, "run", command)
    assert recovery.command("get-state") == b"recovery"
    assert calls == [["adb", "-s", SERIAL, "get-state"]]

    def fails(*_args: object, **_kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(subprocess, "run", fails)
    with pytest.raises(FatalError, match="ADB operation failed"):
        recovery.command("get-state")


def test_backup_for_another_dot_is_refused_once_the_serial_is_known(
    saved: pathlib.Path,
) -> None:
    with pytest.raises(FatalError, match="different device"):
        ubi.load_backup(saved, "ANOTHER-DOT", "bundle-hash")
    assert ubi.load_backup(saved, None, "bundle-hash")["serial"] == SERIAL
    assert set(ubi.load_backup(saved, SERIAL, "bundle-hash")["volumes"]) == set(
        ubi.BACKUP_VOLUMES
    )


def test_backup_is_verified_private_and_resumable(
    recovery: ubi.Recovery, saved: pathlib.Path
) -> None:
    report = recovery.backup(saved, inventory(), "bundle-hash")
    assert set(report["volumes"]) == set(ubi.BACKUP_VOLUMES)
    if os.name != "nt":  # Windows keeps no modes
        assert saved.stat().st_mode & 0o777 == 0o700
        assert all(path.stat().st_mode & 0o777 == 0o600 for path in saved.iterdir())
    assert not (saved / "backup.partial").exists()


@pytest.mark.parametrize("serial", [None, "G0922K016303070U"])
def test_backup_records_the_serial_it_was_taught(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, serial: str | None
) -> None:
    def read(*_args: object, **kwargs: object) -> types.SimpleNamespace:
        kwargs["stdout"].write(b"data")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", read)
    recovery = ubi.Recovery(None)
    recovery.serial = serial
    monkeypatch.setattr(
        recovery, "remote_digest", lambda _: hashlib.sha256(b"data").hexdigest()
    )
    directory = tmp_path / "backup"
    report = recovery.backup(directory, inventory(), "bundle-hash")
    assert report["serial"] == (serial or "")
    written = json.loads((directory / "backup.json").read_text())
    assert written["serial"] == (serial or "")


def test_backup_with_no_serial_suits_any_dot(saved: pathlib.Path) -> None:
    path = saved / "backup.json"
    report = json.loads(path.read_text())
    report["serial"] = ""
    path.write_text(json.dumps(report))
    for serial in (None, "ANOTHER-DOT"):
        assert ubi.load_backup(saved, serial, "bundle-hash")["serial"] == ""


def test_head_reads_a_volume_s_start_and_refuses_what_holds_no_data(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, ...]] = []

    def command(*arguments: str, **_kwargs: object) -> bytes:
        asked.append(arguments)
        return b"the TEE"

    monkeypatch.setattr(recovery, "command", command)
    volume = ubi.Volume("tee1", "/dev/ubi0_2", 9, 100, 0)
    assert recovery.head(volume, 7) == b"the TEE"
    assert asked == [("exec-out", "head -c 7 /dev/ubi0_2")]
    # The Echo answered with less than the volume holds
    with pytest.raises(FatalError, match="Truncated"):
        recovery.head(volume, 8)
    with pytest.raises(FatalError, match="no data"):
        recovery.head(volume, 0)
    with pytest.raises(FatalError, match="no data"):
        recovery.head(volume, 10)
    # An erased volume, and one in the middle of an update
    for empty in (
        ubi.Volume("tee1", "/dev/ubi0_2", 0, 100, 0),
        ubi.Volume("tee1", "/dev/ubi0_2", 4, 100, 1),
    ):
        with pytest.raises(FatalError, match="no data"):
            recovery.head(empty, 4)
    assert len(asked) == 2


@pytest.mark.parametrize(
    "problem",
    ["serial", "bundle", "volume-set", "size", "hash", "symlink", "incomplete"],
)
def test_invalid_backup_cannot_resume(saved: pathlib.Path, problem: str) -> None:
    path = saved / "backup.json"
    report = json.loads(path.read_text())
    if problem == "serial":
        report["serial"] = "OTHER"
    elif problem == "bundle":
        report["bundle"] = "OTHER"
    elif problem == "volume-set":
        report["volumes"].pop("misc")
    elif problem == "size":
        report["volumes"]["system_a"]["size"] = 5
    elif problem == "hash":
        (saved / "system_a.bin").write_bytes(b"evil")
    elif problem == "symlink":
        (saved / "system_a.bin").unlink()
        (saved / "system_a.bin").symlink_to(saved / "boot_a.bin")
    path.write_text("{" if problem == "incomplete" else json.dumps(report))
    with pytest.raises(FatalError):
        ubi.load_backup(saved, SERIAL, "bundle-hash")


@pytest.mark.parametrize(
    "source",
    ["/dev/ubi0_0", "/dev/ubiblock0_0", "/dev/block/ubiblock0_0", "ubi0:system_a"],
)
def test_mounted_targets_refused(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    monkeypatch.setattr(
        recovery, "shell", lambda _: source + " /system squashfs ro 0 0"
    )
    with pytest.raises(FatalError, match="mounted"):
        recovery.unmounted(inventory())
    monkeypatch.setattr(recovery, "shell", lambda _: "tmpfs /tmp tmpfs rw 0 0")
    recovery.unmounted(inventory())


def test_partial_backup_is_never_overwritten(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "backup"
    directory.mkdir()
    (directory / "system_a.bin").write_bytes(b"partial")
    with pytest.raises(FatalError, match="incomplete"):
        recovery.backup(directory, inventory(), "bundle")
    (directory / "system_a.bin").unlink()
    volumes = inventory()
    volumes["boot_a"] = ubi.Volume("boot_a", "/dev/ubi0_1", 0, 100, 1)

    def read(*_args: object, **kwargs: object) -> types.SimpleNamespace:
        kwargs["stdout"].write(b"data")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", read)
    monkeypatch.setattr(
        recovery, "remote_digest", lambda _: hashlib.sha256(b"data").hexdigest()
    )
    with pytest.raises(FatalError, match="interrupted"):
        recovery.backup(directory, volumes, "bundle")
    assert not (directory / "backup.json").exists()


def test_raw_head_dumps_a_partition_reads_its_start_and_takes_the_dump_away(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = b"MMM\x01" + b"\0" * 12
    calls: list[object] = []
    answer = {"count": len(data), "hash": hashlib.sha256(data).hexdigest()}

    def shell(command: str) -> str:
        calls.append(("shell", command))
        if "sha256sum" in command:
            return f"{answer['count']}\n{answer['hash']}  -"
        return ""

    monkeypatch.setattr(recovery, "shell", shell)
    monkeypatch.setattr(
        recovery,
        "command",
        lambda *arguments: calls.append(("command", *arguments)) or data,
    )
    assert recovery.raw_head("brhgptlk_0", len(data)) == data
    assert calls == [
        ("shell", "rm -f /tmp/firebreak-raw; dump_image brhgptlk_0 /tmp/firebreak-raw"),
        ("command", "exec-out", "head -c 16 /tmp/firebreak-raw"),
        (
            "shell",
            (
                "set -o pipefail; head -c 16 /tmp/firebreak-raw | wc -c; "
                "head -c 16 /tmp/firebreak-raw | sha256sum"
            ),
        ),
        ("shell", "rm /tmp/firebreak-raw; sync"),
    ]
    # A read adb cut short, a dump shorter than asked, and bytes that are not the
    # dump's each stop the run, and leave no dump behind
    with pytest.raises(FatalError, match="Truncated raw read: brhgptlk_1"):
        recovery.raw_head("brhgptlk_1", len(data) + 1)
    assert calls[-1] == ("shell", "rm /tmp/firebreak-raw; sync")
    answer["count"] = len(data) - 1
    with pytest.raises(FatalError, match="Truncated raw read"):
        recovery.raw_head("brhgptlk_1", len(data))
    answer.update(count=len(data), hash="0" * 64)
    with pytest.raises(FatalError, match="Truncated raw read"):
        recovery.raw_head("brhgptlk_1", len(data))
    answer["hash"] = ""
    with pytest.raises(FatalError, match="Truncated raw read"):
        recovery.raw_head("brhgptlk_1", len(data))
    calls.clear()

    def command(*arguments: str) -> bytes:
        calls.append(("command", *arguments))
        raise FatalError(message="adb went")

    monkeypatch.setattr(recovery, "command", command)
    with pytest.raises(FatalError, match="adb went"):
        recovery.raw_head("brhgptlk_1", 4)
    assert calls[-1] == ("shell", "rm /tmp/firebreak-raw; sync")
    calls.clear()

    def dump_fails(command: str) -> str:
        calls.append(("shell", command))
        if "dump_image" in command:
            raise FatalError(message="dump_image failed")
        return ""

    # A dump that fails part way leaves none of itself behind either
    monkeypatch.setattr(recovery, "shell", dump_fails)
    with pytest.raises(FatalError, match="dump_image failed"):
        recovery.raw_head("brhgptlk_2", 4)
    assert calls == [
        ("shell", "rm -f /tmp/firebreak-raw; dump_image brhgptlk_2 /tmp/firebreak-raw"),
        ("shell", "rm /tmp/firebreak-raw; sync"),
    ]


def test_raw_partition_is_written_with_twrp_s_tools_and_read_back(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "brhgptlk_0.img"
    image.write_bytes(b"\xd0\x0d\xfe\xed" + b"\0" * 12)
    said: list[str] = []
    pushed: list[str] = []
    state = {"flashed": False}

    def shell(command: str) -> str:
        said.append(command)
        if command.startswith("flash_image"):
            state["flashed"] = True
        if command.startswith("dump_image"):
            # dump_image pads the rest of the last erase block with zeros
            held = image.read_bytes() + b"\0" * 48
            if not state["flashed"]:
                held = b"the launch bootloader".ljust(64, b"\0")
            return hashlib.sha256(held[: image.stat().st_size]).hexdigest()
        return ""

    monkeypatch.setattr(recovery, "shell", shell)

    def push(_path: pathlib.Path, remote: str) -> None:
        pushed.append(remote)

    monkeypatch.setattr(recovery, "push", push)
    assert not recovery.raw_carries("brhgptlk_0", image)
    recovery.write_raw("brhgptlk_0", image)
    assert pushed == [ubi.REMOTE_RAW]
    assert said == [
        (
            "dump_image brhgptlk_0 /tmp/firebreak-raw; "
            "head -c 16 /tmp/firebreak-raw | sha256sum"
        ),
        "flash_image brhgptlk_0 /tmp/firebreak-raw; sync",
        (
            "dump_image brhgptlk_0 /tmp/firebreak-raw; "
            "head -c 16 /tmp/firebreak-raw | sha256sum"
        ),
        "rm /tmp/firebreak-raw; sync",
    ]


def test_raw_partition_that_did_not_take_stops_and_keeps_the_image_for_a_look(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "brhgptlk_1.img"
    image.write_bytes(b"\xd0\x0d\xfe\xed" + b"\0" * 12)
    said: list[str] = []

    def shell(command: str) -> str:
        said.append(command)
        return "0" * 64 if command.startswith("dump_image") else ""

    monkeypatch.setattr(recovery, "shell", shell)
    monkeypatch.setattr(recovery, "push", lambda *_: None)
    with pytest.raises(FatalError, match="Raw partition readback mismatch: brhgptlk_1"):
        recovery.write_raw("brhgptlk_1", image)
    assert said[-1].startswith("dump_image")


@pytest.mark.parametrize(
    "wrong", [None, "state", "product", "uid", "cmdline", "version"]
)
def test_recovery_identity(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch, wrong: str | None
) -> None:
    monkeypatch.setattr(
        recovery, "command", lambda *_a: b"device" if wrong == "state" else b"recovery"
    )
    responses = {
        "cat /proc/cmdline": ("cmdline", "root=/dev/ram0"),
        "getprop ro.product.device": ("product", "cannoli"),
        "getprop ro.twrp.version": ("version", "3.7.0_9-0"),
        "id -u": ("uid", "0"),
    }
    monkeypatch.setattr(
        recovery,
        "shell",
        lambda command: (
            "wrong" if wrong == responses[command][0] else responses[command][1]
        ),
    )
    if wrong:
        with pytest.raises(FatalError):
            recovery.check()
    else:
        recovery.check()


def test_remote_hash_checks_count_and_update_marker(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    volume = inventory()["system_a"]
    commands = []
    monkeypatch.setattr(
        recovery,
        "shell",
        lambda command: commands.append(command) or f"4\n{'a' * 64}  -",
    )
    assert recovery.remote_digest(volume) == "a" * 64
    assert len(commands) == 1
    assert ">" not in commands[0]
    assert "|" in commands[0]
    assert "pipefail" in commands[0]
    with pytest.raises(FatalError):
        recovery.remote_digest(volume, 101)
    monkeypatch.setattr(recovery, "shell", lambda _: "3\nbad")
    with pytest.raises(FatalError, match="Truncated"):
        recovery.remote_digest(volume)
    monkeypatch.setattr(recovery, "shell", lambda _: "4")
    with pytest.raises(FatalError, match="Truncated"):
        recovery.remote_digest(volume)
    monkeypatch.setattr(recovery, "shell", lambda _: "4\nnot-a-hash")
    with pytest.raises(FatalError, match="checksum"):
        recovery.remote_digest(volume)


def test_shell_requires_its_markers_and_passes_stderr_on_failure(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ubi.secrets, "token_hex", lambda _: "marker")
    asked: list[str] = []
    waits: list[int] = []
    reply: list[bytes] = [b""]

    def running(*arguments: object, timeout: int = 0) -> bytes:
        asked.append(arguments[-1])  # type: ignore[arg-type]
        waits.append(timeout)
        return reply[0]

    monkeypatch.setattr(recovery, "command", running)
    end = b"\nFIREBREAK_marker-end\n"
    # What the command says on stderr is kept apart from its output.
    for reply[0], output in [
        (b"ok\nFIREBREAK_marker:0\n" + end, "ok"),
        (b"ok\r\nFIREBREAK_marker:0\r\n\nFIREBREAK_marker-end\r\n", "ok"),
        (b"ok\nFIREBREAK_marker:0\na note on stderr\n" + end, "ok"),
    ]:
        assert recovery.shell("id") == output
    # A caller's timeout is the ADB command's: a long build on the Echo waits.
    assert recovery.shell("id", timeout=1800) == "ok"
    assert waits == [180, 180, 180, 1800]
    assert asked[-1].endswith(
        "(set -e; id) 2>"
        + ubi.ERRORS
        + "; result=$?; printf '\\nFIREBREAK_marker:%s\\n'"
        ' "$result"; cat '
        + ubi.ERRORS
        + "; rm -f "
        + ubi.ERRORS
        + "; printf '\\nFIREBREAK_marker-end\\n'"
    )
    # An answer cut off anywhere, before the status, after it, or with something
    # after the end, is no answer.
    for reply[0] in [
        b"",
        b"ok",
        b"ok\nFIREBREAK_marker:1\n",
        b"ok\nFIREBREAK_marker:0\ntrailing",
        b"ok\nFIREBREAK_marker:",
        b"ok\nFIREBREAK_marker:0\n" + end + b"late",
    ]:
        with pytest.raises(
            FatalError, match=r"Recovery command failed or its response was truncated"
        ):
            recovery.shell("id")
    # What recovery said of a failed command is passed on: stderr's last line, or
    # the output's when stderr said nothing.  Two failures on a Dot (2026-12-01)
    # went unexplained without this: toybox's losetup and mount both say it on stderr.
    reply[0] = b"ok\nFIREBREAK_marker:1\nmount: Invalid argument\n" + end
    with pytest.raises(FatalError, match=r"truncated: mount: Invalid argument"):
        recovery.shell("mount")
    reply[0] = b"partial\nFIREBREAK_marker:1\nfirst line\nsecond line, no newline" + end
    with pytest.raises(FatalError, match=r"truncated: second line, no newline"):
        recovery.shell("mount")
    reply[0] = b"last line of output\nFIREBREAK_marker:2\n\n" + end
    with pytest.raises(FatalError, match=r"truncated: last line of output"):
        recovery.shell("mount")


def test_ubi_inventory_rejects_ambiguous_and_incomplete_tables(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "\n".join(
        f"ubi0_{i}\n{name}\n4\n1\n100\n0" for i, name in enumerate(ubi.BACKUP_VOLUMES)
    )
    monkeypatch.setattr(recovery, "shell", lambda _: raw)
    assert recovery.volumes() == inventory()
    bads = [
        "",
        raw + "\nextra",
        raw.replace("ubi0_0", "ubi0_../../etc"),
        raw.replace("system_a", "boot_a"),
        raw.replace("\n4\n", "\nno\n"),
        raw.replace("\n100\n", "\n1\n"),
        raw.replace("system_a", "something_else"),
    ]
    for bad in bads:
        monkeypatch.setattr(recovery, "shell", lambda _, bad=bad: bad)
        with pytest.raises(FatalError):
            recovery.volumes()


def test_where_recovery_gives_no_loop_device_nothing_is_mounted(
    recovery: ubi.Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    # nothing named, or named outside /dev: toybox's device may lie under /dev/block
    for answer in ("", "none", "tmp/block/loop0"):

        def shell(command: str, answer: str = answer) -> str:
            said.append(command)
            return answer

        monkeypatch.setattr(recovery, "shell", shell)
        with pytest.raises(FatalError, match="no loop device"):
            recovery.readable({"init.rc": b""})
    assert said == ["losetup -fsr /tmp/firebreak-image"] * 3


def test_without_a_serial_adb_addresses_the_one_echo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_kwargs: object) -> types.SimpleNamespace:
        calls.append(args)
        return types.SimpleNamespace(stdout=b"recovery")

    monkeypatch.setattr(subprocess, "run", run)
    assert ubi.Recovery(None).command("get-state") == b"recovery"
    assert calls == [["adb", "get-state"]]
    for bad in ("", "../bad", "a", "x" * 65):
        with pytest.raises(FatalError, match="USB serial"):
            ubi.Recovery(bad)


def test_write_has_the_echo_s_kernel_read_the_system_image_before_flash_sees_it(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "image"
    image.write_bytes(b"data")
    calls, held = listening(recovery, monkeypatch)
    held["init.rc"] = b"import /init.firebreak.rc\n"
    monkeypatch.setattr(recovery, "volumes", inventory)
    monkeypatch.setattr(recovery, "remote_digest", lambda *_args: ubi.digest(image))
    volume = inventory()["system_a"]
    recovery.write(volume, image, squashfs={"init.rc": b"import /init.firebreak.rc\n"})
    assert calls[:7] == [
        "cat /proc/mounts",
        "/tmp/firebreak-image",
        "losetup -fsr /tmp/firebreak-image",
        (
            "mkdir -p /mnt/firebreak; mount -t squashfs -o ro /dev/block/loop3"
            " /mnt/firebreak"
        ),
        "cat /mnt/firebreak/init.rc",
        (
            "umount /mnt/firebreak 2>/dev/null || true;"
            " losetup -d /dev/block/loop3 || true"
        ),
        ubi.REMOTE_HELPER + " check /dev/ubi0_0 system_a /tmp/firebreak-image",
    ]
    # A file the kernel reads otherwise is unmounted again, and nothing more is asked.
    calls.clear()
    with pytest.raises(FatalError, match=r"kernel reads init\.rc otherwise"):
        recovery.write(volume, image, squashfs={"init.rc": b"another init.rc\n"})
    assert calls[-1] == (
        "umount /mnt/firebreak 2>/dev/null || true; losetup -d /dev/block/loop3 || true"
    )
    assert not any("firebreak-ubivol" in call for call in calls)
    # Without files to read, the image goes straight to the helper.
    calls.clear()
    recovery.write(volume, image)
    assert calls[2:3] == [
        ubi.REMOTE_HELPER + " check /dev/ubi0_0 system_a /tmp/firebreak-image"
    ]


def test_write_stages_and_verifies_image(
    recovery: ubi.Recovery, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "image"
    image.write_bytes(b"data")
    calls = []
    monkeypatch.setattr(recovery, "command", lambda *args: calls.append(args))
    monkeypatch.setattr(
        recovery,
        "shell",
        lambda command: (
            calls.append(command)
            or (ubi.digest(image) if "sha256sum" in command else "")
        ),
    )
    monkeypatch.setattr(recovery, "volumes", inventory)
    monkeypatch.setattr(recovery, "remote_digest", lambda *_args: ubi.digest(image))
    recovery.write(inventory()["system_a"], image)
    assert any(
        isinstance(command, str) and " write /dev/ubi0_0 system_a " in command
        for command in calls
    )
    monkeypatch.setattr(recovery, "remote_digest", lambda *_args: "bad")
    with pytest.raises(FatalError, match="readback"):
        recovery.write(inventory()["system_a"], image)
    monkeypatch.setattr(recovery, "shell", lambda _: "wrong")
    with pytest.raises(FatalError, match="staging"):
        recovery.push(image, "/tmp/image")
