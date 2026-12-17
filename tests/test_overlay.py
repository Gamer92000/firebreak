from __future__ import annotations

import io
import json
import subprocess
import zipfile
from typing import TYPE_CHECKING

import pytest

from firebreak import overlay, squashfs
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

MEMBERS = {"demo.rules": b"allow demo demo process *\n", "tool": b"tool"}
REFUSED = "not one firebreak can read"
ROOTED = ((b"security.selinux", b"u:object_r:rootfs:s0"),)
SYSTEM = ((b"security.selinux", b"u:object_r:system_file:s0"),)
TOOL = {"like": "system", "member": "tool", "mode": "755", "path": "system/demo/tool"}
GOOD = {
    "build": "8349",
    "files": [TOOL],
    "format": 1,
    "imports": [],
    "name": "demo",
    "policy": [{"rules": "demo.rules"}],
    "version": "2026.11.29.190024",
}


def changed(**fields: object) -> dict:
    return {**GOOD, **fields}


def listed() -> squashfs.Node:
    return squashfs.Node(squashfs.Kind.FILE, 0o755, 1000, 2000, 5, b"ls", xattrs=SYSTEM)


@pytest.mark.parametrize(
    "entry",
    [
        "tool",
        {"like": "system", "member": "tool", "mode": 493},
        {"like": "system", "mode": 493, "path": "system/tool"},
        {
            "like": "system",
            "member": "overlay.json",
            "mode": 493,
            "path": "system/tool",
        },
        {"like": "system", "member": "tool", "mode": "rwx", "path": "system/tool"},
        {"like": "system", "member": "tool", "mode": 0o10_000, "path": "system/tool"},
        {"like": "system", "member": "tool", "mode": True, "path": "system/tool"},
        {"like": 7, "member": "tool", "mode": 493, "path": "system/tool"},
        {**TOOL, "replace": 1},
        {**TOOL, "path": "../tool"},
        {**TOOL, "path": "/system/tool"},
        {**TOOL, "path": "system/./tool"},
        {**TOOL, "path": "system tool"},
        {**TOOL, "path": "s/" + "a" * 1024},
    ],
)
def test_a_file_entry_firebreak_cannot_read_is_refused(entry: object) -> None:
    with pytest.raises(FatalError, match=REFUSED):
        overlay.read(zipped(manifest=changed(files=[entry])))


def test_a_file_looking_like_a_node_that_is_not_there_is_refused() -> None:
    elsewhere = changed(files=[{**TOOL, "like": "nowhere"}])
    with pytest.raises(FatalError, match="the image has no nowhere"):
        overlay.read(zipped(manifest=elsewhere)).apply(tree())


def test_a_layer_directory_is_made_once_and_shared_by_its_files() -> None:
    members = {**MEMBERS, "second": b"second"}
    manifest = changed(
        files=[
            *GOOD["files"],
            {**TOOL, "member": "second", "path": "system/demo/second"},
        ]
    )
    held = tree()
    overlay.read(zipped(manifest=manifest, members=members)).apply(held)
    assert sorted(held.at("system/demo").children) == ["second", "tool"]


def test_a_layer_is_read_and_its_file_takes_its_look_from_its_model() -> None:
    layer = overlay.read(zipped())
    assert (layer.name, layer.version, layer.build, layer.imports) == (
        "demo",
        "2026.11.29.190024",
        "8349",
        (),
    )
    assert layer.policy == (("rules", MEMBERS["demo.rules"]),)
    held = tree()
    layer.apply(held)
    made = held.at("system/demo")
    assert (made.mode, made.uid, made.gid, made.mtime, made.xattrs) == (
        0o755,
        1000,
        2000,
        5,
        SYSTEM,
    )
    assert held.at("system/demo/tool").content == b"tool"
    assert held.at("init.rc").content == b"on init\n"


def test_a_layer_that_cannot_be_read_as_a_file_is_named(tmp_path: pathlib.Path) -> None:
    with pytest.raises(FatalError, match="the layer cannot be read"):
        overlay.load(tmp_path / "nowhere.zip")
    source = tmp_path / "demo.zip"
    source.write_bytes(zipped())
    assert overlay.load(source).name == "demo"


def test_a_layer_that_names_no_build_is_refused() -> None:
    # A layer made before a layer had to name the Fire OS build it is for
    manifest = {key: value for key, value in GOOD.items() if key != "build"}
    with pytest.raises(FatalError, match=r"it names no Fire OS build"):
        overlay.read(zipped(manifest=manifest))


def test_a_layer_with_no_manifest_is_refused() -> None:
    with pytest.raises(FatalError, match=r"no overlay\.json"):
        overlay.read(zipped(manifest=None, members={"tool": b"t"}))


@pytest.mark.parametrize(
    "fields",
    [
        {"build": ""},
        {"build": 8349},
        {"build": "\x07"},
        {"build": "b" * 17},
        {"name": "Demo"},
        {"name": 7},
        {"version": "\x07"},
        {"version": "v" * 65},
        {"files": "tool"},
        {
            "files": [
                {"like": "system", "member": "tool", "mode": 493, "path": "system/tool"}
            ]
            * 2
        },
        {"imports": "init.rc"},
        {"policy": "demo.rules"},
    ],
)
def test_a_manifest_s_lists_and_names_are_checked(fields: dict) -> None:
    with pytest.raises(FatalError, match=REFUSED):
        overlay.read(zipped(manifest=changed(**fields)))


def test_a_manifest_that_is_not_json_or_of_this_format_is_refused() -> None:
    with pytest.raises(FatalError, match="not JSON"):
        overlay.read(zipped(manifest=b"{no"))
    for manifest in (changed(format=2), []):
        with pytest.raises(FatalError, match="no manifest of format 1"):
            overlay.read(zipped(manifest=manifest))


def test_a_member_twice_or_a_layer_too_large_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    twice = io.BytesIO()
    with zipfile.ZipFile(twice, "w") as archive:
        archive.writestr(overlay.MANIFEST, json.dumps(GOOD))
        archive.writestr(overlay.MANIFEST, json.dumps(GOOD))
    with pytest.raises(FatalError, match="a member twice"):
        overlay.read(twice.getvalue())
    monkeypatch.setattr(overlay, "TOTAL", 10)
    with pytest.raises(FatalError, match="or too much in it"):
        overlay.read(zipped())


def test_a_mirror_script_is_given_the_printed_rules_in_a_file() -> None:
    script = b'#!/bin/sh\nprintf "%s\\n" "$#"\ncat "$1"\n'
    assert overlay.mirrored(script, b"printed rules\n") == b"1\nprinted rules\n"


def test_a_mirror_script_runs_under_the_sh_that_is_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    def recording(
        arguments: list[str], **_options: object
    ) -> subprocess.CompletedProcess:
        seen.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, stdout=b"rules\n")

    monkeypatch.setattr(overlay.subprocess, "run", recording)
    monkeypatch.setattr(overlay, "shell", lambda: "/Git/usr/bin/sh.exe")
    overlay.mirrored(b'#!/bin/sh\ncat "$1"\n', b"rules\n")
    assert [arguments[0] for arguments in seen] == ["/Git/usr/bin/sh.exe"]


def test_a_mirror_script_that_fails_or_writes_nothing_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(FatalError, match=r"wrote no rules: $"):
        overlay.mirrored(b'#!/bin/sh\ncat "$1"\n', b"  \n")
    with pytest.raises(FatalError, match=r"wrote no rules.*failed here"):
        overlay.mirrored(b"#!/bin/sh\necho failed here >&2; exit 1\n", b"rules\n")
    monkeypatch.setattr(overlay, "SECONDS", 1)
    with pytest.raises(FatalError, match="did not run"):
        overlay.mirrored(b"#!/bin/sh\nsleep 20\n", b"rules\n")


def test_a_mirror_script_with_no_sh_to_run_it_names_what_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(overlay, "shell", lambda: None)
    monkeypatch.setattr(overlay.sys, "platform", "win32")
    with pytest.raises(FatalError, match=r"run with sh.*usr.bin.*troubleshooting"):
        overlay.mirrored(b"#!/bin/sh\n", b"rules\n")


@pytest.mark.parametrize(
    ("mode", "read"),
    [(493, 0o755), (0o700, 0o700), ("755", 0o755), (0o644, 0o644), ("0644", 0o644)],
)
def test_a_mode_given_as_a_number_or_an_octal_word_is_read(
    mode: object, read: int
) -> None:
    layer = overlay.read(zipped(manifest=changed(files=[{**TOOL, "mode": mode}])))
    assert layer.files[0].mode == read


def test_a_path_already_taken_is_refused_unless_the_layer_says_to_replace_it() -> None:
    taken = {**TOOL, "mode": 493, "path": "system/ls"}
    with pytest.raises(FatalError, match="already has system/ls"):
        overlay.read(zipped(manifest=changed(files=[taken]))).apply(tree())
    held = tree()
    overlay.read(zipped(manifest=changed(files=[{**taken, "replace": True}]))).apply(
        held
    )
    assert held.at("system/ls").content == b"tool"


def test_a_path_through_a_file_is_refused() -> None:
    through = changed(files=[{**TOOL, "path": "system/ls/tool"}])
    with pytest.raises(FatalError, match="ls is not a directory"):
        overlay.read(zipped(manifest=through)).apply(tree())


@pytest.mark.parametrize(
    "steps",
    [
        [{"mirror": "demo.rules", "rules": "demo.rules"}],
        [{"print": "demo.rules"}],
        [{"rules": "elsewhere"}],
        [{"rules": "overlay.json"}],
        ["demo.rules"],
        [{"rules": "demo.rules"}] * (overlay.STEPS + 1),
    ],
)
def test_a_policy_step_firebreak_cannot_read_is_refused(steps: list) -> None:
    with pytest.raises(FatalError, match=REFUSED):
        overlay.read(zipped(manifest=changed(policy=steps)))


def test_an_image_a_layer_is_baked_into_round_trips() -> None:
    held = squashfs.read(squashfs.write(tree()))
    overlay.read(zipped()).apply(held)
    squashfs.same(held, squashfs.read(squashfs.write(held)))
    assert held.at("system/demo/tool").content == b"tool"


def test_an_import_that_is_no_file_of_the_layer_is_refused() -> None:
    with pytest.raises(FatalError, match="an import is no file of the layer"):
        overlay.read(zipped(manifest=changed(imports=["init.demo.rc"])))


def test_imports_are_appended_to_init_rc_and_the_imported_file_looks_like_init() -> (
    None
):
    members = {**MEMBERS, "demo.rc": b"service demo /system/demo/tool\n"}
    manifest = changed(
        files=[
            *GOOD["files"],
            {
                "like": "init.rc",
                "member": "demo.rc",
                "mode": 420,
                "path": "init.demo.rc",
            },
        ],
        imports=["init.demo.rc"],
    )
    held = tree()
    overlay.read(zipped(manifest=manifest, members=members)).apply(held)
    assert held.at("init.rc").content == b"on init\n\nimport /init.demo.rc\n"
    assert held.at("init.demo.rc").xattrs == ROOTED
    assert held.at("init.demo.rc").mode == 0o644


def test_the_sh_a_mirror_script_needs_is_on_path_or_is_git_for_windows_s(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setattr(
        overlay.shutil, "which", lambda name: "/usr/bin/sh" if name == "sh" else None
    )
    assert overlay.shell() == "sh"
    for variable, _ in overlay.GITS:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(overlay.shutil, "which", lambda _name: None)
    monkeypatch.setattr(overlay.sys, "platform", "linux")
    assert overlay.shell() is None
    monkeypatch.setattr(overlay.sys, "platform", "win32")
    assert overlay.shell() is None
    held = tmp_path / "Programs" / "Git" / "usr" / "bin" / "sh.exe"
    held.parent.mkdir(parents=True)
    held.write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert overlay.shell() == str(held)
    monkeypatch.delenv("LOCALAPPDATA")
    git = tmp_path / "Elsewhere" / "Git" / "cmd" / "git.exe"
    git.parent.mkdir(parents=True)
    git.write_bytes(b"")
    other = git.parent.parent / "bin" / "sh.exe"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"")
    monkeypatch.setattr(
        overlay.shutil, "which", lambda name: str(git) if name == "git" else None
    )
    assert overlay.shell() == str(other)


@pytest.mark.parametrize("data", [b"", b"not a zip", b"PK\x03\x04" + b"\0" * 30])
def test_what_is_not_a_zip_is_refused(data: bytes) -> None:
    with pytest.raises(FatalError, match="not a ZIP"):
        overlay.read(data)


def tree() -> squashfs.Node:
    system = squashfs.Node(
        squashfs.Kind.DIR,
        0o755,
        1000,
        2000,
        5,
        children={"ls": listed()},
        xattrs=SYSTEM,
    )
    return squashfs.Node(
        squashfs.Kind.DIR,
        0o755,
        0,
        0,
        1,
        children={
            "init.rc": squashfs.Node(
                squashfs.Kind.FILE, 0o644, 0, 0, 1, b"on init\n", xattrs=ROOTED
            ),
            "system": system,
        },
        xattrs=ROOTED,
    )


def zipped(
    manifest: object | None = GOOD, members: dict[str, bytes] | None = None
) -> bytes:
    """Give a layer's ZIP holding `manifest` and `members`, no manifest for None.

    Returns:
        The ZIP's bytes.

    """
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as archive:
        if manifest is not None:
            archive.writestr(
                overlay.MANIFEST,
                manifest if isinstance(manifest, bytes) else json.dumps(manifest),
            )
        for name, data in (MEMBERS if members is None else members).items():
            archive.writestr(name, data)
    return held.getvalue()
