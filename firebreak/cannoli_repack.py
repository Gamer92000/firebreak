"""What makes a Cannoli Echo's rooted system image out of the stock one: the edits the
OS builder made to the same stock files, applied to the stock image on the computer,
with the one policy patch run by magiskpolicy in recovery. The Echo cannot unpack an
image on itself, its data partition being 179 MiB; the computer holds the tree, and
recovery only sees the policy, and at the end the image it writes.
"""

from __future__ import annotations

import functools
import pathlib
import re
import tempfile
from typing import TYPE_CHECKING

from firebreak import ext4, overlay, squashfs
from firebreak.plugin import ROOT_MOUNT, ROOT_RULES, STOCK_MOUNT
from firebreak.ubi import Recovery, require
from firebreak.ui import FatalError, passed, say

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from firebreak.plugin import Nand

ADB_FLAG = b"if [ $(( $FOS_FLAGS_ADB_ON & $FOSFLAGS )) != 0 ]; then"
ADB_KEYS = b"u:object_r:adb_keys_file:s0"  # the label adbd may read /adb_keys by
ADB_OFF = 4
ADB_ON = b"if true; then"
EDITED = (
    "default.prop",
    "fstab.mt8519",
    "init.fosflags.sh",
    "init.mt851x_amazon.rc",
    "init.rc",
    "system/etc/hosts",
    "system/etc/init/on_demand_update_engine.rc",
)
ENV = "LD_LIBRARY_PATH=/system/lib:/system/vendor/lib:/sbin"
FSTAB = "fstab.mt8519"
LINKER = (
    "if [ ! -x /system/bin/linker ]; then mkdir -p /system/bin;"
    " ln -sf /sbin/linker /system/bin/linker; fi"
)
MIRROR_SECONDS = 120  # given to a layer's mirror script
POLICY = "/tmp/firebreak-policy"  # ruff: ignore[hardcoded-temp-file]
PROPERTIES = ((b"ro.secure", b"0"), (b"ro.debuggable", b"1"), (b"ro.adb.secure", b"0"))
ROOTED_RC = (
    b"on boot\n"
    b"    setprop service.adb.tcp.port -1\n"
    b"    setprop persist.sys.usb.config adb\n"
    b"    setprop sys.usb.config adb\n"
)
SYSTEM_LIMIT = 131088384
UPDATER = re.compile(rb"^(service (?:otad|update_engine) .*)$", re.MULTILINE)
UPDATE_HOSTS = (
    b"amzdigitaldownloads.edgesuite.net",
    b"d1s31zyz7dcc2d.cloudfront.net",
    b"d1s31zyz7dcc2d.cloudfront.prod.ota-cloudfront.net",
    b"prod.ota-cloudfront.net",
    b"softwareupdates.amazon.com",
    b"updates.amazon.com",
)
WRITTEN = ("init.rc", "init.firebreak.rc", "sbin/adbd", "sepolicy")


def block_updates(text: bytes) -> bytes:
    return (
        text + b"\n" + b"".join(b"127.0.0.1 " + host + b"\n" for host in UPDATE_HOSTS)
    )


def disable_updates(text: bytes) -> bytes:
    edited, count = UPDATER.subn(rb"\1\n    disabled", text)
    require(count == 1, "Unexpected stock updater service")
    return edited


# Rewrites one stock file as the rooted system has it. `secure` locks adb to the keys
# in /adb_keys; without it, adb takes any computer.
def edited(
    name: str,
    text: bytes,
    fstab: str = FSTAB,
    *,
    mounts: tuple[bytes, bytes] = (STOCK_MOUNT, ROOT_MOUNT),
    secure: bool = False,
) -> bytes:
    by_name: dict[str, Callable[[bytes], bytes]] = {
        "default.prop": functools.partial(root_properties, secure=secure),
        fstab: functools.partial(unverified, mounts=mounts),
        "init.fosflags.sh": enable_adb,
        "init.mt851x_amazon.rc": disable_updates,
        "init.rc": imports_firebreak,
        "system/etc/hosts": block_updates,
        "system/etc/init/on_demand_update_engine.rc": disable_updates,
    }
    return by_name[name](text)


def enable_adb(text: bytes) -> bytes:
    require(text.count(ADB_FLAG) == 1, "Unexpected stock ADB flag condition")
    text = text.replace(ADB_FLAG, ADB_ON)
    text, count = re.subn(
        rb"^([ \t]+)unset_adb_persistent_property$",
        rb"\1true",
        text,
        flags=re.MULTILINE,
    )
    require(count == ADB_OFF, "Unexpected stock ADB disable calls")
    return text


def imports_firebreak(text: bytes) -> bytes:
    return text + b"\nimport /init.firebreak.rc\n"


def mirrored(
    recovery: Recovery, held: pathlib.Path, index: int, script: bytes
) -> bytes:
    """Run a layer's mirror script in recovery, on the rules magiskpolicy prints there.

    Args:
        recovery: The Echo's recovery.
        held: A directory of the computer, for what goes to recovery.
        index: The policy step, which names the script's files in recovery.
        script: The mirror script.

    Returns:
        The statements the script writes.

    Raises:
        FatalError: When the script fails, is cut off, or writes nothing.

    """
    at = POLICY + f"/{index}"
    push(recovery, held, f"{index}.sh", script)
    recovery.shell(f"{run('--print-rules')} > {POLICY}/printed")
    try:
        recovery.shell(
            f"sh {at}.sh {POLICY}/printed > {at}.rules", timeout=MIRROR_SECONDS
        )
    except FatalError as error:
        raise FatalError(
            message="a mirror script of the layer did not run: " + error.message
        ) from error
    statements = recovery.command("exec-out", "cat " + at + ".rules")
    require(statements.strip() != b"", "a mirror script of the layer wrote no rules")
    return statements


# Patches the stock policy with magiskpolicy in recovery, by the chain in order.
#
# magiskpolicy is Android's, so recovery runs it, on files in its memory: the stock
# policy, then each step's statements, as the OS builder ran it under emulation. A
# mirror step's script runs in recovery too, on the rules magiskpolicy prints. Returns
# the patched policy's bytes.
def policy(
    recovery: Recovery,
    stock: bytes,
    tool: pathlib.Path,
    chain: Sequence[tuple[str, bytes]],
) -> bytes:
    say(text="Patching the SELinux policy in recovery")
    recovery.shell(f"rm -rf {POLICY}; mkdir -p {POLICY}")
    recovery.shell(LINKER)
    with tempfile.TemporaryDirectory() as work:
        held = pathlib.Path(work)
        recovery.push(tool, POLICY + "/magiskpolicy")
        recovery.shell(f"chmod 700 {POLICY}/magiskpolicy")
        push(recovery, held, "sepolicy", stock)
        for index, (kind, data) in enumerate(chain):
            statements = data
            if kind == overlay.MIRROR:
                statements = mirrored(recovery, held, index, data)
            push(recovery, held, f"{index}.rules", statements)
            step = run(f"--apply {index}.rules --save sepolicy.new")
            output = recovery.shell(step + " 2>&1")
            require(
                "does not exist" not in output, "magiskpolicy dropped a rule: " + output
            )
            recovery.shell(f"mv {POLICY}/sepolicy.new {POLICY}/sepolicy")
        patched = recovery.command("exec-out", "cat " + POLICY + "/sepolicy")
    recovery.shell(f"rm -rf {POLICY}")
    require(
        patched[:8] == stock[:8] and patched != stock,
        "The patched policy is not the stock one's shape",
    )
    return patched


def push(recovery: Recovery, work: pathlib.Path, name: str, data: bytes) -> None:
    """Hold `data` here as `name`, and push it to recovery's policy directory."""
    (work / name).write_bytes(data)
    recovery.push(work / name, POLICY + "/" + name)


# Builds the rooted system image on the computer, and tells what to read back through
# the Echo's kernel before it is written: the files firebreak and the layers put there.
#
# The stock image is read whole from the OTA; the files that make the difference are
# replaced in the tree, exactly as the OS builder wrote them; and the tree is written
# as SquashFS again, which is read back and compared before it leaves the computer.
def repack(  # ruff: ignore[too-many-arguments]
    *,
    daemon: pathlib.Path,
    key: bytes | None = None,
    nand: Nand | None = None,
    overlays: Sequence[overlay.Overlay] = (),
    recovery: Recovery,
    stock: pathlib.Path,
    tools: pathlib.Path,
) -> tuple[bytes, dict[str, bytes]]:
    require((tools / "magiskpolicy").is_file(), "Tool archive lacks magiskpolicy")
    files = squashfs if nand is None or not nand.ext4 else ext4
    fstab, limit, mounts, rules = (
        (FSTAB, SYSTEM_LIMIT, (STOCK_MOUNT, ROOT_MOUNT), ROOT_RULES)
        if nand is None
        else (nand.fstab, nand.system_limit, nand.mounts, nand.rules)
    )
    edited_files = tuple(fstab if name == FSTAB else name for name in EDITED)
    tree = files.read(stock.read_bytes())
    chain = (
        ("rules", rules),
        *(step for layer in overlays for step in layer.policy),
    )
    patched = policy(
        recovery, tree.at("sepolicy").content, tools / "magiskpolicy", chain
    )
    tree.put("sepolicy", patched, like="sepolicy")
    tree.put("sbin/adbd", daemon.read_bytes(), like="sbin/adbd")
    tree.put("init.firebreak.rc", ROOTED_RC, like="init.rc")
    for name in edited_files:
        tree.put(
            name,
            edited(
                name,
                tree.at(name).content,
                fstab,
                mounts=mounts,
                secure=key is not None,
            ),
            like=name,
        )
    if key is not None:
        tree.put("adb_keys", key, label=ADB_KEYS, like="default.prop")
    for layer in overlays:
        layer.apply(tree)
    say(text="Building the rooted system image on this computer; this takes a moment")
    image = files.write(tree)
    files.same(tree, files.read(image))
    require(len(image) <= limit, "Repacked system image exceeds its partition")
    passed(message=f"Rooted system image built here: {len(image)} bytes")
    written = (
        *edited_files,
        *WRITTEN,
        *(("adb_keys",) if key is not None else ()),
        *(file.path for layer in overlays for file in layer.files),
    )
    return image, {name: tree.at(name).content for name in written}


def root_properties(text: bytes, *, secure: bool = False) -> bytes:
    for key, value in PROPERTIES:
        wanted = b"1" if secure and key == b"ro.adb.secure" else value
        text, count = re.subn(
            rb"^" + re.escape(key) + rb"=.*$",
            key + b"=" + wanted,
            text,
            flags=re.MULTILINE,
        )
        require(count == 1, "Unexpected stock property: " + key.decode())
    return text + b"\nservice.adb.tcp.port=-1\n"


def run(arguments: str) -> str:
    """Give the command that runs magiskpolicy in recovery's policy directory.

    Returns:
        The command line, for recovery's shell.

    """
    return f"cd {POLICY} && {ENV} ./magiskpolicy --load sepolicy {arguments}"


def unverified(
    text: bytes, mounts: tuple[bytes, bytes] = (STOCK_MOUNT, ROOT_MOUNT)
) -> bytes:
    stock, rooted = mounts
    require(text.count(stock) == 1, "Unexpected stock fstab")
    return text.replace(stock, rooted)
