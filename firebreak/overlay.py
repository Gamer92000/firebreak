"""An optional layer a rooted system image is built with: a ZIP that names files to
add, init files to import and policy rules to apply, and the Fire OS build they are for.

A port for the Echo ships one beside its update bundle. Firebreak takes it with
`unlock --overlay` and bakes it into the image it makes on the computer, as an image
builder used to bake a port in; without a layer the image is plain rooted stock. The
manifest, `overlay.json`, says:

    {"format": 1, "name": "echo-dot-assist", "version": "2026.11.29.190024",
     "build": "8349",
     "files": [{"path": "system/hassmic/hassmic", "member": "hassmic",
                "mode": 493, "like": "system/bin"}],
     "imports": ["init.hassmic.rc"],
     "policy": [{"rules": "cannoli.rules"}, {"mirror": "sepolicy-mirror.sh"},
                {"rules": "hassmic.rules"}]}

A layer is made for one Fire OS build, `build`, as `firebreak builds` names it, and
must name it: `unlock` puts that build on the Echo before it bakes the layer in,
whatever the Echo held. A file takes its owner and its SELinux label from `like`, a
node the image already holds, and its mode from `mode`; the directories of its path
are made the same way. Each of `imports` is a file of the layer that init.rc imports
after firebreak's own. `policy` runs after firebreak's root rules, in order: a `rules`
member holds statements for magiskpolicy; a `mirror` member is a shell script that is
given the policy's rules as magiskpolicy prints them, in a file, and writes statements
to apply. A script of a layer runs on the computer firebreak runs on: take layers from
somewhere you trust.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import TYPE_CHECKING

from firebreak import squashfs
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Mapping

BUILD = 16  # at most this many characters in a build
DAMAGED = "the layer is not one firebreak can read: "
FILES = 4096  # at most this many files, imports and policy steps named
FORMAT = 1
# The folders Git for Windows is installed in, by the variable that names the one
# above each.
GITS = (
    ("PROGRAMFILES", "Git"),
    ("PROGRAMFILES(X86)", "Git"),
    ("LOCALAPPDATA", "Programs/Git"),
)
LENGTH = 1024  # at most this many characters in a path
MANIFEST = "overlay.json"
MIRROR = "mirror"
MIRROR_EMPTY = "a mirror script of the layer wrote no rules: "
MIRROR_FAILED = "a mirror script of the layer did not run"
MODES = 0o7777
NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
NO_SHELL = "a layer's mirror script is run with sh, and this computer has none"
NO_SHELL_WINDOWS = (
    " on its PATH or where Git for Windows is installed: install it, or put its"
    " usr\\bin on PATH where it is elsewhere, as docs/troubleshooting.md says"
)
PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+@-]*(?:/[A-Za-z0-9_][A-Za-z0-9._+@-]*)*")
RULES = "rules"
SECONDS = 120  # given to a mirror script
STEPS = 16  # at most this many policy steps
TOTAL = 64 << 20  # at most this many bytes in a layer
VERSION = 64  # at most this many characters in a version
Step = tuple[str, bytes]  # ("rules", statements) or ("mirror", a script)


@dataclasses.dataclass(frozen=True)
class File:
    """One file a layer adds: where its bytes go, and how the file looks."""

    path: str
    member: str
    mode: int
    like: str
    replace: bool


@dataclasses.dataclass(frozen=True)
class Overlay:
    """A layer as read: the Fire OS build it is made for, what it adds to an image, and
    what it asks of the policy.
    """

    name: str
    version: str
    build: str
    files: tuple[File, ...]
    imports: tuple[str, ...]
    policy: tuple[Step, ...]
    members: dict[str, bytes]

    @staticmethod
    def directory(
        holder: squashfs.Node, part: str, model: squashfs.Node
    ) -> squashfs.Node:
        """Give the directory `part` under `holder`, made like `model` when missing.

        Returns:
            The directory.

        Raises:
            FatalError: When its place is taken by something that is not a directory.

        """
        there = found(holder, part)
        if there is None:
            there = squashfs.Node(
                squashfs.Kind.DIR,
                0o755,
                model.uid,
                model.gid,
                model.mtime,
                xattrs=model.xattrs,
            )
            holder.children[part] = there
        if there.kind is not squashfs.Kind.DIR:
            raise FatalError(message=part + " is not a directory")
        return there

    def apply(self, tree: squashfs.Node) -> None:
        """Add the layer's files to a tree, and its imports to init.rc.

        Raises:
            FatalError: When a path is taken already, its place is not a directory,
        or the node a file looks like is not there.

        """
        for file in self.files:
            model = tree.at(file.like)
            holder = tree
            for part in file.path.split("/")[:-1]:
                holder = self.directory(holder, part, model)
            name = file.path.rpartition("/")[2]
            if found(holder, name) and not file.replace:
                raise FatalError(message="the image already has " + file.path)
            tree.put(file.path, self.members[file.member], like=file.like)
            tree.at(file.path).mode = file.mode
        init = tree.at("init.rc")
        tree.put(
            "init.rc",
            init.content
            + b"".join(f"\nimport /{path}\n".encode() for path in self.imports),
            like="init.rc",
        )


def build_of(manifest: Mapping[str, object]) -> str:
    """Give the Fire OS build a manifest is made for, checked.

    Returns:
        The build.

    Raises:
        FatalError: When the manifest names none.

    """
    value = manifest.get("build")
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or len(value) > BUILD
    ):
        raise FatalError(message=DAMAGED + "it names no Fire OS build")
    return value


def checked(value: object) -> str:
    """Give a path of the manifest, checked to be relative and to stay inside.

    Returns:
        The path.

    Raises:
        FatalError: When it is no path an image can hold.

    """
    if (
        not isinstance(value, str)
        or len(value) > LENGTH
        or not PATH.fullmatch(value)
        or any(part.startswith(".") for part in value.split("/"))
    ):
        raise FatalError(message=DAMAGED + "no path inside the image")
    return value


def file_of(entry: object, held: Mapping[str, bytes]) -> File:
    """Give one file of the manifest as a `File`.

    Returns:
        The file.

    Raises:
        FatalError: When the entry is not one firebreak can read.

    """
    if not isinstance(entry, dict):
        raise FatalError(message=DAMAGED + "a file is no object")
    member = entry.get("member")
    if member not in held or member == MANIFEST:
        raise FatalError(message=DAMAGED + "a file's member is not in the layer")
    mode = entry.get("mode")
    try:
        mode = int(mode, 8) if isinstance(mode, str) else mode
    except ValueError as error:
        raise FatalError(message=DAMAGED + "a file's mode is no mode") from error
    if isinstance(mode, bool) or not isinstance(mode, int) or not 0 <= mode <= MODES:
        raise FatalError(message=DAMAGED + "a file's mode is no mode")
    replace = entry.get("replace", False)
    if not isinstance(replace, bool):
        raise FatalError(message=DAMAGED + "a file's replace is no yes or no")
    return File(
        checked(entry.get("path")), member, mode, checked(entry.get("like")), replace
    )


def found(tree: squashfs.Node, name: str) -> squashfs.Node | None:
    """Tell the node `tree` holds under `name`.

    Returns:
        The node, or None when the tree holds none under that name.

    """
    return tree.children.get(name)


def listed(manifest: Mapping[str, object], key: str) -> list:
    """Give a manifest's list under `key`.

    Returns:
        The list.

    Raises:
        FatalError: When it is no list of at most `FILES` items.

    """
    value = manifest.get(key)
    if not isinstance(value, list) or len(value) > FILES:
        raise FatalError(message=DAMAGED + key + " is no short list")
    return value


def load(path: pathlib.Path) -> Overlay:
    """Read the layer at `path`.

    Returns:
        The layer.

    Raises:
        FatalError: When it cannot be read, or is not one firebreak can read.

    """
    try:
        return read(path.read_bytes())
    except OSError as error:
        raise FatalError(message="the layer cannot be read: " + str(path)) from error


def mirrored(script: bytes, printed: bytes) -> bytes:
    """Run a layer's mirror script on the policy's rules as magiskpolicy printed them.

    Returns:
        The statements the script writes.

    Raises:
        FatalError: When no sh is found to run it with, or the script fails or writes
            nothing.

    """
    with tempfile.TemporaryDirectory() as work:
        source, rules = pathlib.Path(work) / "mirror.sh", pathlib.Path(work) / "rules"
        source.write_bytes(script)
        rules.write_bytes(printed)
        found = shell()
        if found is None:
            raise FatalError(
                message=NO_SHELL + (NO_SHELL_WINDOWS if sys.platform == "win32" else "")
            )
        try:
            done = subprocess.run(
                [found, str(source), str(rules)],
                capture_output=True,
                check=False,
                timeout=SECONDS,
            )
        except (subprocess.SubprocessError, OSError) as error:
            raise FatalError(message=MIRROR_FAILED) from error
    if done.returncode != 0 or not done.stdout.strip():
        raise FatalError(
            message=MIRROR_EMPTY + done.stderr.decode(errors="replace")[-300:]
        )
    return done.stdout


def name_of(manifest: Mapping[str, object]) -> str:
    """Give a manifest's name, checked.

    Returns:
        The name.

    Raises:
        FatalError: When it is no name a layer can have.

    """
    value = manifest.get("name")
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise FatalError(message=DAMAGED + "no name")
    return value


def policy_of(
    manifest: Mapping[str, object], held: Mapping[str, bytes]
) -> tuple[Step, ...]:
    """Give a manifest's policy steps, in order.

    Returns:
        Each step: a rules file's statements, or a mirror script.

    Raises:
        FatalError: When a step is not one firebreak can read, or there are too many.

    """
    steps = listed(manifest, "policy")
    if len(steps) > STEPS:
        raise FatalError(message=DAMAGED + "too many policy steps")
    return tuple(step_of(entry, held) for entry in steps)


def read(data: bytes) -> Overlay:
    """Read a layer from the bytes of its ZIP.

    Returns:
        The layer.

    Raises:
        FatalError: When the ZIP or its manifest is not one firebreak can read.

    """
    infos, held = unzip(data)
    if len(held) != len(infos) or sum(map(len, held.values())) > TOTAL:
        raise FatalError(message=DAMAGED + "a member twice, or too much in it")
    if MANIFEST not in held:
        raise FatalError(message=DAMAGED + "no " + MANIFEST)
    try:
        manifest = json.loads(held[MANIFEST])
    except ValueError as error:
        raise FatalError(message=DAMAGED + "a manifest that is not JSON") from error
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise FatalError(message=DAMAGED + "no manifest of format 1")
    files = tuple(file_of(entry, held) for entry in listed(manifest, "files"))
    if len({file.path for file in files}) != len(files):
        raise FatalError(message=DAMAGED + "a file's path is named twice")
    imports = listed(manifest, "imports")
    if not all(path in [file.path for file in files] for path in imports):
        raise FatalError(message=DAMAGED + "an import is no file of the layer")
    return Overlay(
        name_of(manifest),
        version_of(manifest),
        build_of(manifest),
        files,
        tuple(checked(path) for path in imports),
        policy_of(manifest, held),
        held,
    )


def shell() -> str | None:
    """Name the sh a layer's mirror script runs under.

    Returns:
        `sh` where one is on PATH; on Windows where none is, the `sh.exe` of a Git
        for Windows, by the `git` on PATH or in `GITS`; else None.

    """
    if shutil.which("sh"):
        return "sh"
    if sys.platform != "win32":
        return None
    roots = []
    git = shutil.which("git")
    if git:
        held = pathlib.Path(git).parent
        roots += [held.parent, held]
    roots += [
        pathlib.Path(os.environ[variable], folders)
        for variable, folders in GITS
        if os.environ.get(variable)
    ]
    for root in roots:
        for place in ("usr/bin/sh.exe", "bin/sh.exe"):
            if (root / place).is_file():
                return str(root / place)
    return None


def step_of(entry: object, held: Mapping[str, bytes]) -> Step:
    """Give one policy step of the manifest.

    Returns:
        The step: ("rules", statements) or ("mirror", a script).

    Raises:
        FatalError: When the step is not one firebreak can read.

    """
    if not isinstance(entry, dict) or len(entry) != 1:
        raise FatalError(message=DAMAGED + "a policy step is no single rule or mirror")
    kind, member = next(iter(entry.items()))
    if kind not in {RULES, MIRROR} or member not in held or member == MANIFEST:
        raise FatalError(message=DAMAGED + "a policy step names no member of its own")
    return kind, held[member]


def unzip(data: bytes) -> tuple[list[zipfile.ZipInfo], dict[str, bytes]]:
    """Open the layer's ZIP and read every member.

    Returns:
        The entries and the members' bytes, by name.

    Raises:
        FatalError: When it is not a ZIP archive a layer can be.

    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zipped:
            infos = zipped.infolist()
            return infos, {info.filename: zipped.read(info) for info in infos}
    except (zipfile.BadZipFile, RuntimeError, OSError) as error:
        raise FatalError(message=DAMAGED + "not a ZIP archive") from error


def version_of(manifest: Mapping[str, object]) -> str:
    """Give a manifest's version, checked.

    Returns:
        The version.

    Raises:
        FatalError: When it is no version a layer can have.

    """
    value = manifest.get("version")
    if not isinstance(value, str) or not value.isprintable() or len(value) > VERSION:
        raise FatalError(message=DAMAGED + "no version")
    return value
