# /// script
# dependencies = ["pillow==12.0.0"]
# requires-python = ">=3.12"
# ///
import argparse
import pathlib
import zlib

from PIL import Image, ImageDraw, ImageFont

ACCENT = (0x00, 0xCA, 0xFF, 0xFF)
FONTS = ("Helvetica", "Arial")
SIZE = 480
TEXT = (0xF0, 0xF1, 0xEF, 0xFF)
FRAMES = {
    "running": (("Running", 64, TEXT), ("firebreak", 64, ACCENT)),
    "starting": (
        ("Starting", 64, TEXT),
        ("firebreak", 64, ACCENT),
        ("Tap to cancel", 32, TEXT),
    ),
}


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
    return zlib.compress(image.tobytes(), level=9)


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
        description="Draw the text firebreak shows on a rook's screen."
    )
    parser.add_argument("--font", default="", help="a font name or path")
    parser.add_argument(
        "folder",
        help="where to write rook-screen-NAME.rgba.z, firebreak/devices",
        type=pathlib.Path,
    )
    options = parser.parse_args()
    for frame, words in FRAMES.items():
        output = options.folder / f"rook-screen-{frame}.rgba.z"
        output.write_bytes(drawn(name=options.font, words=words))
        print(f"{output}: {font(name=options.font, size=64).getname()[0]}")


if __name__ == "__main__":
    main()
