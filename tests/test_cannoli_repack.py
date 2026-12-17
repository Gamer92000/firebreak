from __future__ import annotations

import io
import json
import pathlib
import shutil
import subprocess
import tempfile
import zipfile

import pytest

from firebreak import cannoli_repack as repack
from firebreak import overlay, squashfs, ubi
from firebreak.ui import FatalError

AT = repack.POLICY + "/"
ENGINE = b"service update_engine /system/bin/update_engine\n"
FLAGS = (
    b"#!/system/bin/sh\n"
    b"FOSFLAGS=$(( 0 ))\n"
    b"function unset_adb_persistent_property() {\n"
    b"    setprop persist.sys.usb.config none\n"
    b"}\n"
    b"if [ $(( $FOS_FLAGS_ADB_ON & $FOSFLAGS )) != 0 ]; then\n"
    b"    setprop persist.sys.usb.config adb\n"
    b"fi\n"
    b"    unset_adb_persistent_property\n"
    b"    unset_adb_persistent_property\n"
    b"\tunset_adb_persistent_property\n"
    b"    unset_adb_persistent_property\n"
    b"exit 0\n"
)
FSTAB = (
    b"/dev/block/system / squashfs ro wait,verify,slotselect\n"
    b"/dev/block/data /data ubifs rw wait\n"
)
LABEL = (b"security.selinux", b"u:object_r:system_file:s0")
OTAD = b"service otad /system/bin/otad\n    class late_start\n"
PROPS = b"ro.secure=1\nro.debuggable=0\nro.adb.secure=1\nro.build.id=NS6575\n"
SH = shutil.which("sh")
STOCK = {
    "default.prop": PROPS,
    "fstab.mt8519": FSTAB,
    "init.fosflags.sh": FLAGS,
    "init.mt851x_amazon.rc": OTAD,
    "init.rc": b"on early-init\n    write /proc 1\n",
    "sbin/adbd": b"stock adbd",
    "sepolicy": b"\x01\x02SE Linux\x00stock policy",
    "system/etc/hosts": b"127.0.0.1 localhost\n",
    "system/etc/init/on_demand_update_engine.rc": ENGINE,
}
HEADER = STOCK["sepolicy"][:8]
WITH_SH = pytest.mark.skipif(
    SH is None, reason="the stand-in runs a mirror script with sh"
)


class Echo:
    """Recovery on the Echo for the policy patch: what it holds, and what it was asked.

    magiskpolicy is stood in for: the statements of a step are appended to the
    policy, behind `header` where it begins; and `--print-rules` prints the policy as
    it stands. A layer's mirror script runs for real, with this computer's `sh`, on
    the files recovery holds.
    """

    def __init__(self) -> None:
        self.actions: list[tuple[str, ...]] = []
        self.held: dict[str, bytes] = {}
        self.said = ""  # what magiskpolicy says of a step
        self.header = HEADER
        self.steps = 0
        self.work = tempfile.TemporaryDirectory()  # where the mirror script runs

    def command(self, *arguments: str, _timeout: int = 180) -> bytes:
        self.actions.append(("command", *arguments))
        return self.held[arguments[-1].partition("cat ")[2]]

    def mirror(self, command: str, seconds: int) -> None:
        """Run the layer's script as recovery is asked to, and hold what it wrote.

        Raises:
            FatalError: When the script fails, or does not finish in `seconds`.

        """
        _, script, printed, _redirect, output = command.split()
        work = pathlib.Path(self.work.name)
        for remote in (script, printed):
            (work / remote.rsplit("/", 1)[1]).write_bytes(self.held[remote])
        try:
            done = subprocess.run(
                [
                    "sh",
                    *(
                        str(work / remote.rsplit("/", 1)[1])
                        for remote in (script, printed)
                    ),
                ],
                capture_output=True,
                check=False,
                timeout=seconds,
            )
        except subprocess.TimeoutExpired as error:
            raise FatalError(message="TWRP " + ubi.FAILED) from error
        said = done.stderr.decode().strip().splitlines()
        if done.returncode:
            raise FatalError(
                message="Recovery command failed or its response was truncated: "
                + (said[-1] if said else "")
            )
        self.held[output] = done.stdout

    def push(self, path: pathlib.Path, remote: str) -> None:
        self.actions.append(("push", path.name, remote))
        self.held[remote] = path.read_bytes()

    def shell(self, command: str, timeout: int = 180) -> str:
        self.actions.append(("shell", command))
        if "./magiskpolicy" in command and "--apply" in command:
            rules = self.held[AT + command.split("--apply ", 1)[1].split(" ", 1)[0]]
            body = self.held[AT + "sepolicy"][len(self.header) :] if self.steps else b""
            self.held[AT + "sepolicy.new"] = self.header + body + rules
            self.steps += 1
            return self.said
        if command.startswith(f"cd {repack.POLICY} ") and "--print-rules" in command:
            self.held[AT + "printed"] = self.held[AT + "sepolicy"]
            return ""
        if command.startswith("sh "):
            self.mirror(command, timeout)
            return ""
        if command.startswith("mv "):
            _, source, target = command.split()
            self.held[target] = self.held.pop(source)
        return ""  # rm, mkdir, chmod, the linker


@pytest.fixture
def inputs(tmp_path: pathlib.Path) -> dict:
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "magiskpolicy").write_bytes(b"the policy tool")
    daemon = tmp_path / "adbd"
    daemon.write_bytes(b"our adbd")
    return {"daemon": daemon, "stock": stock_image(tmp_path), "tools": tools}


def build(
    inputs: dict, echo: Echo, overlays: tuple[overlay.Overlay, ...] = ()
) -> tuple[bytes, dict[str, bytes]]:
    return repack.repack(overlays=overlays, recovery=echo, **inputs)


def directory(*children: tuple[str, squashfs.Node]) -> squashfs.Node:
    return squashfs.Node(
        squashfs.Kind.DIR, 0o755, 0, 0, 1230768000, children=dict(children)
    )


def file(content: bytes) -> squashfs.Node:
    return squashfs.Node(
        squashfs.Kind.FILE, 0o644, 0, 0, 1230768000, content, xattrs=(LABEL,)
    )


def layer(
    tmp_path: pathlib.Path,
    *steps: dict,
    path: str = "system/demo/tool",
    script: bytes = b'#!/bin/sh\ncat "$1"\n',
) -> overlay.Overlay:
    """Give a layer: a file at `path` looking like adbd's node, an init file it imports.

    Returns:
        The layer, read from a ZIP under `tmp_path`.

    """
    manifest = {
        "build": "8349",
        "files": [
            {"like": "sbin/adbd", "member": "tool", "mode": "755", "path": path},
            {
                "like": "init.rc",
                "member": "demo.rc",
                "mode": 420,
                "path": "init.demo.rc",
            },
        ],
        "format": 1,
        "imports": ["init.demo.rc"],
        "name": "demo",
        "policy": list(steps),
        "version": "1",
    }
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as zipped:
        zipped.writestr("overlay.json", json.dumps(manifest))
        zipped.writestr("tool", b"#!/system/bin/sh\n")
        zipped.writestr("demo.rc", b"service demo /system/bin/tool\n")
        zipped.writestr("demo.rules", b"allow demo demo process *\n")
        zipped.writestr("mirror.sh", script)
    source = tmp_path / "demo.zip"
    source.write_bytes(held.getvalue())
    return overlay.load(source)


def stock_image(tmp_path: pathlib.Path) -> pathlib.Path:
    """Give the stock system image: the files firebreak edits, as stock has them.

    Returns:
        The image's path, written under `tmp_path`.

    """
    root = directory(
        ("default.prop", file(PROPS)),
        ("fstab.mt8519", file(FSTAB)),
        ("init.fosflags.sh", file(FLAGS)),
        ("init.mt851x_amazon.rc", file(OTAD)),
        ("init.rc", file(STOCK["init.rc"])),
        ("sbin", directory(("adbd", file(b"stock adbd")))),
        ("sepolicy", file(STOCK["sepolicy"])),
        (
            "system",
            directory((
                "etc",
                directory(
                    ("hosts", file(b"127.0.0.1 localhost\n")),
                    (
                        "init",
                        directory(("on_demand_update_engine.rc", file(ENGINE))),
                    ),
                ),
            )),
        ),
    )
    path = tmp_path / "system.img"
    path.write_bytes(squashfs.write(root))
    return path


def test_a_layer_s_file_that_is_already_in_the_image_is_refused(
    tmp_path: pathlib.Path, inputs: dict
) -> None:
    echo = Echo()
    taken = layer(tmp_path, path="default.prop")
    with pytest.raises(FatalError, match=r"already has default\.prop"):
        build(inputs, echo, (taken,))
    # The policy is patched before the files are put, so that came first.
    assert ("push", "0.rules", AT + "0.rules") in echo.actions


@WITH_SH
def test_a_layer_s_mirror_script_is_cut_off_after_its_seconds(
    tmp_path: pathlib.Path, inputs: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repack, "MIRROR_SECONDS", 1)
    slow = layer(tmp_path, {"mirror": "mirror.sh"}, script=b"#!/bin/sh\nsleep 20\n")
    with pytest.raises(FatalError, match=r"did not run: .*ADB operation failed"):
        build(inputs, Echo(), (slow,))


@WITH_SH
def test_a_layer_s_mirror_script_that_fails_stops_the_repack(
    tmp_path: pathlib.Path, inputs: dict
) -> None:
    failing = layer(
        tmp_path,
        {"mirror": "mirror.sh"},
        script=b"#!/bin/sh\necho failed here >&2; exit 1\n",
    )
    echo = Echo()
    with pytest.raises(FatalError, match=r"did not run: .*failed here"):
        build(inputs, echo, (failing,))
    # Firebreak's own rules are the first step; the layer's script is the second.
    assert ("push", "1.sh", AT + "1.sh") in echo.actions
    assert ("push", "1.rules", AT + "1.rules") not in echo.actions


@WITH_SH
def test_a_layer_s_mirror_script_that_writes_nothing_stops_the_repack(
    tmp_path: pathlib.Path, inputs: dict
) -> None:
    for script in (b"#!/bin/sh\n", b"#!/bin/sh\nprintf '  \\n'\n"):
        silent = layer(tmp_path, {"mirror": "mirror.sh"}, script=script)
        with pytest.raises(
            FatalError, match=r"mirror script of the layer wrote no rules$"
        ):
            build(inputs, Echo(), (silent,))


@WITH_SH
def test_a_layer_s_policy_chain_files_and_imports_are_baked_in(
    tmp_path: pathlib.Path, inputs: dict
) -> None:
    echo = Echo()
    demo = layer(tmp_path, {"rules": "demo.rules"}, {"mirror": "mirror.sh"})
    image, checks = build(inputs, echo, (demo,))
    tree = squashfs.read(image)
    # The chain: firebreak's rules, the layer's, then what its mirror script makes
    # of the printed rules, which print the policy as it stands then.
    first = repack.ROOT_RULES + b"allow demo demo process *\n"
    printed = HEADER + first
    assert tree.at("sepolicy").content == HEADER + first + printed
    assert ("shell", f"{repack.run('--print-rules')} > {AT}printed") in echo.actions
    assert ("push", "2.sh", AT + "2.sh") in echo.actions
    assert ("shell", f"sh {AT}2.sh {AT}printed > {AT}2.rules") in echo.actions
    assert ("command", "exec-out", "cat " + AT + "2.rules") in echo.actions
    applied = repack.run("--apply 2.rules --save sepolicy.new") + " 2>&1"
    assert ("shell", applied) in echo.actions
    tool = tree.at("system/demo/tool")
    assert (tool.content, tool.mode, tool.xattrs) == (
        b"#!/system/bin/sh\n",
        0o755,
        (LABEL,),
    )
    assert tree.at("system/demo").mode == 0o755
    assert tree.at("init.demo.rc").content == b"service demo /system/bin/tool\n"
    assert tree.at("init.rc").content.endswith(
        b"\nimport /init.firebreak.rc\n\nimport /init.demo.rc\n"
    )
    assert set(checks) == {
        *repack.EDITED,
        *repack.WRITTEN,
        "system/demo/tool",
        "init.demo.rc",
    }


def test_a_patched_policy_of_another_shape_is_refused(inputs: dict) -> None:
    echo = Echo()
    echo.header = b"\x08\x07SE Linux"
    with pytest.raises(FatalError, match="not the stock one's shape"):
        build(inputs, echo)


def test_a_policy_tool_that_dropped_a_rule_stops_the_repack(inputs: dict) -> None:
    echo = Echo()
    echo.said = "Error: Type nowhere does not exist\n"
    with pytest.raises(FatalError, match=r"dropped a rule.*nowhere"):
        build(inputs, echo)


def test_a_tool_archive_short_of_the_policy_tool_is_refused_before_recovery_is_touched(
    inputs: dict,
) -> None:
    (inputs["tools"] / "magiskpolicy").unlink()
    echo = Echo()
    with pytest.raises(FatalError, match="Tool archive lacks magiskpolicy"):
        build(inputs, echo)
    assert echo.actions == []


def test_adb_is_switched_on_whatever_amazon_s_flags_say() -> None:
    edited = repack.enable_adb(FLAGS)
    assert edited.count(repack.ADB_ON) == 1
    assert repack.ADB_FLAG not in edited
    assert b"unset_adb_persistent_property\n" not in edited.replace(
        b"function unset_adb_persistent_property() {\n", b""
    )
    assert edited.count(b"    true\n") == 3
    assert b"\ttrue\n" in edited
    with pytest.raises(FatalError, match="ADB flag condition"):
        repack.enable_adb(b"nothing here\n")
    with pytest.raises(FatalError, match="ADB disable calls"):
        repack.enable_adb(FLAGS.replace(b"    unset_adb_persistent_property\n", b"", 1))


def test_an_image_over_its_volume_stops_before_it_leaves(
    inputs: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repack, "SYSTEM_LIMIT", 1000)
    with pytest.raises(FatalError, match="exceeds its partition"):
        build(inputs, Echo())


def test_every_stock_file_has_its_edit_and_the_new_files_are_named() -> None:
    assert set(repack.EDITED) == set(STOCK) - {"sbin/adbd", "sepolicy"}
    for name in repack.EDITED:
        assert repack.edited(name, STOCK[name]) != STOCK[name]
    assert repack.WRITTEN == ("init.rc", "init.firebreak.rc", "sbin/adbd", "sepolicy")


def test_init_imports_firebreak_s_own_file_and_it_asks_for_usb_adb() -> None:
    assert (
        repack.imports_firebreak(b"on boot\n")
        == b"on boot\n\nimport /init.firebreak.rc\n"
    )
    assert repack.ROOTED_RC == (
        b"on boot\n    setprop service.adb.tcp.port -1\n"
        b"    setprop persist.sys.usb.config adb\n    setprop sys.usb.config adb\n"
    )
    assert repack.ROOT_RULES.startswith(b"permissive su\nallow su * * *\n")
    assert repack.SYSTEM_LIMIT == 131088384


def test_the_repack_builds_the_image_here_with_the_os_builder_s_edits(
    inputs: dict,
) -> None:
    echo = Echo()
    image, checks = build(inputs, echo)
    tree = squashfs.read(image)
    assert tree.at("sepolicy").content == HEADER + repack.ROOT_RULES
    assert tree.at("sbin/adbd").content == b"our adbd"
    assert tree.at("init.firebreak.rc").content == repack.ROOTED_RC
    assert tree.at("init.firebreak.rc").xattrs == (LABEL,)
    assert tree.at("init.firebreak.rc").mode == 0o644
    for name in repack.EDITED:
        assert tree.at(name).content == repack.edited(name, STOCK[name])
    assert set(checks) == {*repack.EDITED, *repack.WRITTEN}
    assert all(tree.at(name).content == data for name, data in checks.items())
    asked = echo.actions
    assert asked[0] == ("shell", f"rm -rf {repack.POLICY}; mkdir -p {repack.POLICY}")
    assert ("shell", repack.LINKER) in asked
    assert ("push", "magiskpolicy", AT + "magiskpolicy") in asked
    assert ("shell", "chmod 700 " + AT + "magiskpolicy") in asked
    assert ("push", "sepolicy", AT + "sepolicy") in asked
    assert ("push", "0.rules", AT + "0.rules") in asked
    applied = repack.run("--apply 0.rules --save sepolicy.new") + " 2>&1"
    assert ("shell", applied) in asked
    assert ("shell", f"mv {AT}sepolicy.new {AT}sepolicy") in asked
    assert ("command", "exec-out", "cat " + AT + "sepolicy") in asked
    assert asked[-1] == ("shell", f"rm -rf {repack.POLICY}")


def test_the_repack_leaves_adb_open_with_no_key(inputs: dict) -> None:
    image, checks = build(inputs, Echo())
    tree = squashfs.read(image)
    assert "adb_keys" not in tree.children
    assert "adb_keys" not in checks
    assert b"\nro.adb.secure=0\n" in tree.at("default.prop").content


def test_the_repack_locks_adb_to_the_key_it_is_given(inputs: dict) -> None:
    key = b"QAAAAKEY= someone@computer\n"
    image, checks = repack.repack(key=key, recovery=Echo(), **inputs)
    tree = squashfs.read(image)
    keys = tree.at("adb_keys")
    assert keys.content == key
    assert (keys.mode, keys.uid, keys.gid) == (0o644, 0, 0)
    assert keys.xattrs == ((squashfs.SELINUX, repack.ADB_KEYS),)
    assert b"\nro.adb.secure=1\n" in tree.at("default.prop").content
    assert b"ro.secure=0\nro.debuggable=1\n" in tree.at("default.prop").content
    assert set(checks) == {*repack.EDITED, *repack.WRITTEN, "adb_keys"}
    assert checks["adb_keys"] == key


def test_the_root_properties_leave_every_other_property_alone() -> None:
    edited = repack.root_properties(PROPS)
    assert edited == (
        b"ro.secure=0\nro.debuggable=1\nro.adb.secure=0\nro.build.id=NS6575\n\nservice.adb.tcp.port=-1\n"
    )
    assert repack.root_properties(PROPS, secure=True) == edited.replace(
        b"ro.adb.secure=0", b"ro.adb.secure=1"
    )
    with pytest.raises(FatalError, match=r"ro\.adb\.secure"):
        repack.root_properties(PROPS.replace(b"ro.adb.secure=1\n", b""))


def test_the_system_mount_stops_waiting_for_verity() -> None:
    assert repack.unverified(FSTAB) == FSTAB.replace(
        b"wait,verify,slotselect", b"wait,slotselect"
    )
    with pytest.raises(FatalError, match="stock fstab"):
        repack.unverified(b"/ squashfs ro wait\n")


def test_the_updaters_are_disabled_and_their_hosts_blocked() -> None:
    rc = b"# services\n" + OTAD + b"on boot\n"
    disabled = b"# services\nservice otad /system/bin/otad\n    disabled\n"
    assert repack.disable_updates(rc) == disabled + b"    class late_start\non boot\n"
    assert repack.block_updates(b"127.0.0.1 localhost\n") == (
        b"127.0.0.1 localhost\n\n"
        + b"".join(b"127.0.0.1 " + host + b"\n" for host in repack.UPDATE_HOSTS)
    )
    assert len(repack.UPDATE_HOSTS) == 6
    for rc in (b"on boot\n", b"service otad a\nservice update_engine b\n"):
        with pytest.raises(FatalError, match="updater service"):
            repack.disable_updates(rc)
