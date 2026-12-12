from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from firebreak import screen
from firebreak.devices.biscuit import BISCUIT
from firebreak.devices.rook import ROOK
from firebreak.ui import PROGRESS, SESSION

if TYPE_CHECKING:
    from collections.abc import Callable

    from conftest import FakeAdb


class Inline:
    def __init__(self, *, target: Callable[[], None], **_: object) -> None:
        self.target = target

    def start(self) -> None:
        self.target()


@pytest.fixture(autouse=True)
def hidden(*, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(name="screen", target=SESSION, value=None)
    monkeypatch.setattr(name="RING", target=screen, value=screen.Ring())
    monkeypatch.setattr(name="Thread", target=screen.threading, value=Inline)


def pixel(*, frame: bytes, x: int, y: int) -> tuple[int, int, int]:
    offset = (y * screen.SIZE + x) * 4
    return frame[offset], frame[offset + 1], frame[offset + 2]


def test_a_countdown_fills_the_whole_ring(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    touched = screen.countdown(device=ROOK, seconds=10)
    assert not touched.is_set()
    target = adb.commands(holding="/target")[0]
    assert target.startswith(f"echo 0 {screen.COUNTDOWN_POSITIONS} 1000 100 ")
    assert adb.commands(holding="getevent -c 1")


def test_a_countdown_on_a_device_without_a_screen_is_never_touched(
    *, adb: FakeAdb
) -> None:
    touched = screen.countdown(device=BISCUIT, seconds=10)
    assert not touched.is_set()
    assert adb.asked == []


def test_a_device_without_a_screen_is_left_alone(*, adb: FakeAdb) -> None:
    screen.start(device=BISCUIT, seconds=60)
    assert adb.asked == []
    assert SESSION.screen is None


def test_a_failed_push_leaves_twrp_running(*, adb: FakeAdb) -> None:
    adb.answers["firebreak-screen"] = ["", (1, "adb: error: no devices")]
    screen.start(device=ROOK, seconds=60)
    assert SESSION.screen is None
    assert not adb.commands(holding="kill -STOP")


def test_a_missing_adb_does_not_stop_the_run(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    screen.start(device=ROOK, seconds=10)
    adb.answers["/target"] = [FileNotFoundError("adb")]
    screen.advance(estimate=5)
    assert SESSION.screen is not None


def test_a_push_that_times_out_leaves_twrp_running(*, adb: FakeAdb) -> None:
    adb.answers["firebreak-screen"] = [
        "",
        subprocess.TimeoutExpired(cmd="adb", timeout=120),
    ]
    screen.start(device=ROOK, seconds=60)
    assert SESSION.screen is None


def test_a_screen_that_does_not_start_resumes_twrp(*, adb: FakeAdb) -> None:
    screen.start(device=ROOK, seconds=60)
    assert SESSION.screen is None
    assert adb.commands(holding="kill -CONT")


def test_a_screen_that_stops_answering_does_not_stop_the_run(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    screen.start(device=ROOK, seconds=10)
    adb.answers["/target"] = [subprocess.TimeoutExpired(cmd="adb", timeout=20)]
    screen.advance(estimate=5)
    screen.stop()
    assert SESSION.screen is None


def test_a_step_past_the_estimate_holds_the_ring_full(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    screen.start(device=ROOK, seconds=10)
    screen.advance(estimate=30)
    screen.advance(estimate=5)
    targets = adb.commands(holding="/target")
    assert targets[-2].startswith("echo 0 500 3000 ")
    assert targets[-1].startswith("echo 500 500 500 ")


def test_a_tap_at_the_end_of_a_countdown_still_counts(*, adb: FakeAdb) -> None:
    assert not screen.tapped()
    adb.answers["kill -STOP"] = [screen.STARTED]
    screen.countdown(device=ROOK, seconds=10)
    adb.answers["/touched ]"] = [screen.TOUCHED]
    assert screen.tapped()


def test_a_tap_in_a_countdown_is_reported(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    adb.answers["getevent"] = [screen.TOUCHED]
    touched = screen.countdown(device=ROOK, seconds=10)
    assert touched.is_set()


def test_each_step_moves_the_ring_by_its_share_of_the_estimate(*, adb: FakeAdb) -> None:
    adb.answers["kill -STOP"] = [screen.STARTED]
    screen.start(device=ROOK, seconds=100)
    PROGRESS.begin(estimate=10, label="short")
    PROGRESS.begin(estimate=90, label="long")
    PROGRESS.end()
    screen.stop()
    targets = adb.commands(holding="/target")
    assert targets[0].startswith("echo 0 50 1000 ")
    assert targets[1].startswith("echo 50 500 9000 ")
    assert targets[-1].startswith("echo stop ")
    assert SESSION.screen is None


def test_stopping_a_screen_never_started_sends_nothing(*, adb: FakeAdb) -> None:
    screen.stop()
    assert adb.asked == []


def test_the_flood_alternates_two_packets_of_whole_events() -> None:
    flood = screen.flooded(events=((3, 0x35, 1), (0, 0, 0), (3, 0x35, 2), (0, 0, 0)))
    events = [
        screen.EVENT.unpack_from(flood, offset)[2:]
        for offset in range(0, len(flood), screen.EVENT.size)
    ]
    assert len(flood) % screen.EVENT.size == 0
    assert len(events) == 2 * screen.FLOOD
    assert events[:4] == [(3, 0x35, 1), (0, 0, 0), (3, 0x35, 2), (0, 0, 0)]


def test_the_ring_fills_clockwise_from_twelve_o_clock() -> None:
    base, deltas = screen.frames(name="running", positions=screen.POSITIONS)
    assert len(deltas) == screen.POSITIONS
    top = pixel(frame=base, x=240, y=240 - screen.RADIUS)
    assert top == screen.TRACK
    first_row, first = deltas[0]
    assert first_row == 240 - screen.RADIUS - screen.WIDTH // 2
    full = bytearray(base)
    for row, data in deltas:
        full[row * screen.ROW : row * screen.ROW + len(data)] = data
    assert pixel(frame=bytes(full), x=240, y=240 - screen.RADIUS) == screen.ARC
    assert pixel(frame=bytes(full), x=240 + screen.RADIUS, y=240) == screen.ARC
    assert pixel(frame=bytes(full), x=0, y=0) == (0, 0, 0)
    quarter = deltas[screen.POSITIONS // 4 - 1][0]
    assert 200 < quarter < 260
    assert first
