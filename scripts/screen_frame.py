# /// script
# dependencies = ["pillow==12.0.0"]
# requires-python = ">=3.12"
# ///
import argparse
import math
import pathlib
import struct
import zlib

from PIL import Image, ImageDraw, ImageFont

ACCENT = (0x00, 0xCA, 0xFF, 0xFF)
ARC = (0xFF, 0xFF, 0xFF)
DELTA = struct.Struct("<HI")
FONTS = ("Helvetica", "Arial")
RADIUS = 231
SAMPLES = 4
SIZE = 480
ROW = SIZE * 4
TEXT = (0xF0, 0xF1, 0xEF, 0xFF)
FRAMES = {
    "running": (500, (("Running", 64, TEXT), ("firebreak", 64, ACCENT))),
    "starting": (
        200,
        (
            ("Starting", 64, TEXT),
            ("firebreak", 64, ACCENT),
            ("Tap to cancel", 32, TEXT),
        ),
    ),
}
TRACK = (0x30, 0x30, 0x30)
WIDTH = 6


def drawn(*, name: str, words: tuple[tuple[str, int, tuple[int, ...]], ...]) -> bytes:
    image = Image.new(color=(0, 0, 0, 0xFF), mode="RGBA", size=(SIZE, SIZE))
    draw = ImageDraw.Draw(im=image)
    lines = [size * 9 / 8 for _, size, _ in words]
    top = SIZE / 2 - sum(lines) / 2
    for (word, size, color), line in zip(words, lines, strict=True):
        draw.text(
            anchor="mm",
            fill=color,
            font=font(name=name, size=size),
            text=word,
            xy=(SIZE / 2, top + line / 2),
        )
        top += line
    return image.tobytes()


def filled(*, positions: int, text: bytes) -> bytes:
    frame = bytearray(text)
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
        painted(covered=covered, frame=frame, inside=inside, offset=offset, under=text)
    out = [bytes(frame)]
    for step in range(1, positions + 1):
        offsets = reached.get(step, [])
        for offset in offsets:
            covered[offset] += 1
        for offset in set(offsets):
            painted(
                covered=covered, frame=frame, inside=inside, offset=offset, under=text
            )
        rows = [offset // ROW for offset in offsets] or [0]
        first, last = min(rows), max(rows)
        data = bytes(frame[first * ROW : (last + 1) * ROW])
        out.append(DELTA.pack(first, len(data)) + data)
    return zlib.compress(b"".join(out), level=9)


def font(*, name: str, size: int) -> ImageFont.FreeTypeFont:
    for each in (name,) if name else FONTS:
        try:
            return ImageFont.truetype(font=each, size=size)
        except OSError:
            continue
    message = f"no font found among {', '.join((name,) if name else FONTS)}"
    raise SystemExit(message)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Draw the frames firebreak shows on a rook's screen."
    )
    parser.add_argument("--font", default="", help="a font name or path")
    parser.add_argument(
        "folder",
        help="where to write rook-screen-NAME.z, firebreak/devices",
        type=pathlib.Path,
    )
    options = parser.parse_args()
    for frame, (positions, words) in FRAMES.items():
        output = options.folder / f"rook-screen-{frame}.z"
        output.write_bytes(
            filled(positions=positions, text=drawn(name=options.font, words=words))
        )
        print(f"{output}: {font(name=options.font, size=64).getname()[0]}")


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


if __name__ == "__main__":
    main()
