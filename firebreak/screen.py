from __future__ import annotations

import dataclasses
import functools
import math
import pathlib
import struct
import subprocess
import tempfile
import threading
import zlib
from typing import TYPE_CHECKING

from firebreak.host import adb_shell, run
from firebreak.plugin import Feature
from firebreak.ui import SESSION

if TYPE_CHECKING:
    from firebreak.plugin import Device

ARC = (0xFF, 0xFF, 0xFF)
BUTTONS = "/dev/input/event4"
CAPPED = 90
COUNTDOWN_POSITIONS = 200
DEVICES = pathlib.Path(__file__).parent / "devices"
EVENT = struct.Struct("<qqHHi")
FLOOD = 512
POSITIONS = 500
RADIUS = 231
REMOTE = "/tmp/firebreak-screen"  # ruff: ignore[hardcoded-temp-file]
ROW = 480 * 4
LOOP = f"""cur=0
last=
start=0
now() {{
    read up rest < /proc/uptime
    echo $((${{up%.*}} * 100 + 1${{up#*.}} - 100))
}}
while [ -e {REMOTE}/target ]; do
    t=$(cat {REMOTE}/target 2>/dev/null)
    [ "$t" = stop ] && break
    if [ "$t" != "$last" ]; then
        last=$t
        start=$(now)
    fi
    set -- $t
    a=${{1:-0}}
    b=${{2:-0}}
    n=${{3:-0}}
    c=${{4:-{CAPPED}}}
    goal=$a
    if [ "$n" -gt 0 ] && [ "$b" -gt "$a" ]; then
        el=$(($(now) - start))
        [ $el -gt $n ] && el=$n
        goal=$((a + (b - a) * el / n * c / 100))
    fi
    if [ $cur -lt $goal ]; then
        step=$(((goal - cur + 9) / 10))
        while [ $step -gt 0 ]; do
            cur=$((cur + 1))
            for f in {REMOTE}/d/$(printf %04d $cur).*; do
                [ -e "$f" ] || continue
                dd if=$f of=/dev/graphics/fb0 bs={ROW} seek=${{f##*.}} 2>/dev/null
            done
            step=$((step - 1))
        done
    else
        sleep 0.05
    fi
done
touch {REMOTE}/done 2>/dev/null
"""
SAMPLES = 4
SIZE = 480
STARTED = "screen-started"
START = (
    "kill -STOP $(pidof recovery)"
    f" && dd if={REMOTE}/base of=/dev/graphics/fb0 bs={ROW} 2>/dev/null"
    " && echo 0,0 > /sys/class/graphics/fb0/pan"
    f" && (nohup sh {REMOTE}/loop.sh </dev/null >/dev/null 2>&1 &)"
    f" && echo {STARTED}"
)
TIMEOUT = 20
TOUCHED = "screen-touched"
TOUCHSCREEN = "/dev/input/event5"
STOP = (
    f"echo stop > {REMOTE}/target; n=0;"
    f" while [ ! -e {REMOTE}/done ] && [ $n -lt 30 ]; do sleep 0.1; n=$((n + 1)); done;"
    f" dd if={REMOTE}/flood-touch of={TOUCHSCREEN} bs=4080 2>/dev/null;"
    f" dd if={REMOTE}/flood-buttons of={BUTTONS} bs=4080 2>/dev/null;"
    " kill -CONT $(pidof recovery);"
    f" twrp print ' ' >/dev/null; rm -rf {REMOTE}"
)
TRACK = (0x30, 0x30, 0x30)
WATCH = (
    "for e in {buttons} {touchscreen}; do"
    " (exec </dev/null >/dev/null 2>&1; getevent -c 1 $e && touch {remote}/touched) &"
    " done; n=0; while [ ! -e {remote}/touched ] && [ $n -lt {ticks} ]; do"
    " sleep 0.1; n=$((n + 1)); done; [ -e {remote}/touched ] && echo {touched}"
)
WIDTH = 6


@dataclasses.dataclass
class Ring:
    done: int = 0
    positions: int = POSITIONS
    total: int = 0


RING = Ring()


def advance(*, capped: int = CAPPED, estimate: int) -> None:
    start = position(seconds=RING.done)
    RING.done += estimate
    told(
        command=f"echo {start} {position(seconds=RING.done)} {estimate * 100}"
        f" {capped} > {REMOTE}/target"
    )


def countdown(*, device: Device, seconds: int) -> threading.Event:
    touched = threading.Event()
    if not start(device=device, name="starting", seconds=seconds):
        return touched
    advance(capped=100, estimate=seconds)

    def watched() -> None:
        if told(
            command=WATCH.format(
                buttons=BUTTONS,
                remote=REMOTE,
                ticks=seconds * 10,
                touched=TOUCHED,
                touchscreen=TOUCHSCREEN,
            ),
            timeout=seconds + TIMEOUT,
        ).endswith(TOUCHED):
            touched.set()

    threading.Thread(daemon=True, target=watched).start()
    return touched


def flooded(*, events: tuple[tuple[int, int, int], ...]) -> bytes:
    return b"".join(
        EVENT.pack(0, 0, kind, code, value)
        for index in range(FLOOD)
        for kind, code, value in events[index % 2 * 2 : index % 2 * 2 + 2]
    )


@functools.cache
def frames(*, name: str, positions: int) -> tuple[bytes, tuple[tuple[int, bytes], ...]]:
    frame = bytearray(
        zlib.decompress((DEVICES / f"rook-screen-{name}.rgba.z").read_bytes())
    )
    under = bytes(frame)
    inside: dict[int, int] = {}
    reached: dict[int, list[int]] = {}
    middle = SIZE / 2
    for y in range(SIZE):
        for x in range(SIZE):
            if abs(math.hypot(x + 0.5 - middle, y + 0.5 - middle) - RADIUS) > WIDTH:
                continue
            offset = (y * SIZE + x) * 4
            for sample in range(SAMPLES * SAMPLES):
                across = x + (sample % SAMPLES + 0.5) / SAMPLES - middle
                down = y + (sample // SAMPLES + 0.5) / SAMPLES - middle
                if abs(math.hypot(across, down) - RADIUS) >= WIDTH / 2:
                    continue
                inside[offset] = inside.get(offset, 0) + 1
                turn = math.atan2(across, -down) % math.tau
                reached.setdefault(int(turn / math.tau * positions) + 1, []).append(
                    offset
                )
    covered = dict.fromkeys(inside, 0)
    for offset in inside:
        painted(covered=covered, frame=frame, inside=inside, offset=offset, under=under)
    base = bytes(frame)
    deltas = []
    for step in range(1, positions + 1):
        offsets = reached.get(step, [])
        for offset in offsets:
            covered[offset] += 1
        for offset in set(offsets):
            painted(
                covered=covered, frame=frame, inside=inside, offset=offset, under=under
            )
        rows = [offset // ROW for offset in offsets] or [0]
        first, last = min(rows), max(rows)
        deltas.append((first, bytes(frame[first * ROW : (last + 1) * ROW])))
    return base, tuple(deltas)


def painted(
    *,
    covered: dict[int, int],
    frame: bytearray,
    inside: dict[int, int],
    offset: int,
    under: bytes,
) -> None:
    whole = SAMPLES * SAMPLES
    arc, ring = covered[offset], inside[offset]
    for channel in range(3):
        frame[offset + channel] = round(
            (
                ARC[channel] * arc
                + TRACK[channel] * (ring - arc)
                + under[offset + channel] * (whole - ring)
            )
            / whole
        )


def position(*, seconds: int) -> int:
    return min(RING.positions, RING.positions * seconds // RING.total)


def start(*, device: Device, name: str = "running", seconds: int) -> bool:
    if Feature.SCREEN not in device.features or seconds <= 0:
        return False
    positions = COUNTDOWN_POSITIONS if name == "starting" else POSITIONS
    base, deltas = frames(name=name, positions=positions)
    with tempfile.TemporaryDirectory() as folder:
        local = pathlib.Path(folder)
        (local / "base").write_bytes(base)
        (local / "flood-buttons").write_bytes(
            flooded(events=((1, 114, 1), (0, 0, 0), (1, 114, 0), (0, 0, 0)))
        )
        (local / "flood-touch").write_bytes(
            flooded(events=((3, 0x35, 1), (0, 0, 0), (3, 0x35, 2), (0, 0, 0)))
        )
        (local / "loop.sh").write_text(LOOP)
        (local / "target").write_text("0 0 0\n")
        (local / "d").mkdir()
        for step, (row, data) in enumerate(deltas, start=1):
            (local / "d" / f"{step:04d}.{row}").write_bytes(data)
        told(command=f"rm -rf {REMOTE}")
        try:
            pushed = run(arguments=["adb", "push", local, REMOTE], timeout=120)
        except subprocess.TimeoutExpired:
            return False
    if pushed.returncode != 0:
        return False
    RING.done, RING.positions, RING.total = 0, positions, seconds
    SESSION.screen = advance
    if told(command=START).endswith(STARTED):
        return True
    stop()
    return False


def stop() -> None:
    if SESSION.screen is None:
        return
    SESSION.screen = None
    told(command=STOP)


def tapped() -> bool:
    if SESSION.screen is None:
        return False
    return told(command=f"[ -e {REMOTE}/touched ] && echo {TOUCHED}").endswith(TOUCHED)


def told(*, command: str, timeout: float = TIMEOUT) -> str:
    try:
        return adb_shell(command=command, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
