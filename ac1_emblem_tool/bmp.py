"""Convert 64x64 indexed PS1 artwork to and from Windows BMP files."""

import struct
from itertools import batched
from math import dist

from PIL import Image, ImageColor

from .card import IMAGE_SIZE, SIDE, validate_artwork

type RGB = tuple[int, int, int]

BMP_TRANSPARENT = ImageColor.getrgb("#FF80FE")[:3]
BMP_HEADER = struct.Struct("<2sI4xI")
BMP_INFO = struct.Struct("<IiiHHII8xI4x")
OPAQUE_BLACK = 0x8000
MAX_VISIBLE_COLORS = 15

# For 32-bit BI_RGB the fourth byte is reserved, not an alpha channel.
RAW_MODES = {1: "P;1", 4: "P;4", 8: "P", 24: "BGR", 32: "BGRX"}


def _channels(word: int) -> RGB:
    """Split a PS1 color into its three 5-bit channels."""
    return word & 31, (word >> 5) & 31, (word >> 10) & 31


def _opaque_word(red: int, green: int, blue: int) -> int:
    """Pack three 5-bit channels into a visible PS1 color."""
    return (red | green << 5 | blue << 10) or OPAQUE_BLACK


def _bmp_rgb(word: int) -> RGB:
    """Convert a PS1 color to RGB using #FF80FE for transparency."""
    if word == 0:
        return BMP_TRANSPARENT

    red, green, blue = (value << 3 | value >> 2 for value in _channels(word))
    return red, green, blue


def _bmp_word(color: RGB) -> int:
    """Convert a BMP color to a PS1 color while keeping black visible."""
    if color == BMP_TRANSPARENT:
        return 0

    red, green, blue = ((value * 31 + 127) // 255 for value in color)
    return _opaque_word(red, green, blue)


def _visible_word(word: int) -> int:
    """Clear the flag bit unless it keeps black visible."""
    if word == OPAQUE_BLACK:
        return word

    return word & 0x7FFF


def emblem_image(pixels: bytes, palette: tuple[int, ...]) -> Image.Image:
    """Build an indexed image from the emblem's pixels and palette."""
    validate_artwork(pixels, palette)

    image = Image.frombytes("P", (SIDE, SIDE), pixels)
    image.putpalette(b"".join(bytes(_bmp_rgb(word)) for word in palette))

    # Several palette entries can be transparent. Opaque black is 0x8000.
    image.info["transparency"] = bytes(255 if word else 0 for word in palette)

    return image


def encode_bmp(pixels: bytes, palette: tuple[int, ...]) -> bytes:
    """Encode an emblem as a 4-bit indexed BMP."""
    image = emblem_image(pixels, palette)

    # Pillow's BMP writer saves indexed images at 8 bits.
    colors = _palette_bytes(image, "BGRX")
    rows = image.tobytes("raw", "P;4", 0, -1)

    offset = BMP_HEADER.size + BMP_INFO.size + len(colors)
    header = BMP_HEADER.pack(b"BM", offset + IMAGE_SIZE, offset)
    info = BMP_INFO.pack(BMP_INFO.size, SIDE, SIDE, 1, 4, 0, IMAGE_SIZE, 16)

    return header + info + colors + rows


def _palette_bytes(image: Image.Image, mode: str) -> bytes:
    """Return the palette bytes in the requested format."""
    palette = image.getpalette(mode)

    if not palette:
        raise ValueError("The indexed image has no palette.")

    return bytes(palette)


def _palette_colors(image: Image.Image) -> list[RGB]:
    """Return the palette colors as RGB triples."""
    return list(batched(_palette_bytes(image, "RGB"), 3, strict=True))


def _load_bmp(data: bytes) -> Image.Image:
    """Check the BMP and load its pixels with Pillow."""
    if len(data) < BMP_HEADER.size + BMP_INFO.size or not data.startswith(b"BM"):
        raise ValueError("Expected a Windows BMP file.")

    _, _, offset = BMP_HEADER.unpack_from(data)
    dib, width, height, planes, depth, compression, _, count = BMP_INFO.unpack_from(
        data, BMP_HEADER.size
    )
    palette_start = BMP_HEADER.size + dib

    if dib < BMP_INFO.size or palette_start > offset:
        raise ValueError("Unsupported or damaged BMP header.")

    if width != SIDE or abs(height) != SIDE:
        raise ValueError(f"Expected a 64x64 bitmap, got {width}x{abs(height)}.")

    if planes != 1 or depth not in RAW_MODES or compression:
        raise ValueError("Use an uncompressed 1-, 4-, 8-, 24-, or 32-bit Windows BMP.")

    # At 64 pixels wide, every supported depth already has four-byte row alignment.
    stride = width * depth // 8
    end = offset + SIDE * stride

    if end > len(data):
        raise ValueError("The BMP pixel data is truncated.")

    orientation = -1 if height > 0 else 1
    mode = "P" if depth <= 8 else "RGB"
    image = Image.frombytes(
        mode,
        (SIDE, SIDE),
        data[offset:end],
        "raw",
        RAW_MODES[depth],
        stride,
        orientation,
    )

    if mode == "RGB":
        return image

    count = count or 1 << depth
    palette_end = palette_start + count * 4

    if count > 1 << depth or palette_end > offset:
        raise ValueError("The BMP palette is invalid or truncated.")

    image.putpalette(data[palette_start:palette_end], "BGRX")
    return image


def _new_palette(colors: list[int]) -> tuple[int, ...]:
    """Build a 16-color palette with transparency at index zero."""
    return (0, *colors) + (0,) * (MAX_VISIBLE_COLORS - len(colors))


def _quantize(words: list[int]) -> tuple[bytes, tuple[int, ...]]:
    """Reduce the image to 15 visible colors or fewer."""
    # Keep both halves nonempty even if one color dominates the image.
    # Pillow handles median splits using the frequency of each visible pixel.
    rgb = b"".join(bytes(_channels(word)) for word in words if word)
    image = Image.frombytes("RGB", (len(rgb) // 3, 1), rgb)
    reduced = image.quantize(
        colors=MAX_VISIBLE_COLORS,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )

    indices = iter(reduced.tobytes())
    pixels = bytes(next(indices) + 1 if word else 0 for word in words)
    colors = [_opaque_word(*color) for color in _palette_colors(reduced)]

    return pixels, _new_palette(colors)


def _nearest_bmp_index(word: int, palette: tuple[int, ...]) -> int:
    """Find the closest palette entry with the same transparency."""
    candidates = [i for i, color in enumerate(palette) if bool(color) == bool(word)]

    if not candidates:
        kind = "opaque" if word else "transparent"
        raise ValueError(
            f"The selected save palette contains no {kind} color. Import without --keep-palette."
        )

    target = _channels(word)
    return min(candidates, key=lambda i: dist(target, _channels(palette[i])))


def _map_pixels(
    words: list[int],
    original_pixels: bytes,
    palette: tuple[int, ...],
    keep_palette: bool,
) -> tuple[bytes, tuple[int, ...]]:
    """Map pixels to palette entries and reuse matching indices."""
    unique = dict.fromkeys(words)
    visible = tuple(_visible_word(word) for word in palette)

    if not keep_palette and unique.keys() - set(visible):
        opaque = [word for word in unique if word]

        if len(opaque) > MAX_VISIBLE_COLORS:
            return _quantize(words)

        palette = _new_palette(opaque)
        visible = palette

    nearest = {word: _nearest_bmp_index(word, palette) for word in unique}

    # Preserve duplicate palette entries and their flags when an editor saves in true color.
    encoded = bytes(
        old if visible[old] == word else nearest[word]
        for old, word in zip(original_pixels, words, strict=True)
    )

    return encoded, palette


def decode_bmp(
    data: bytes,
    original_pixels: bytes,
    original_palette: tuple[int, ...],
    keep_palette: bool = False,
) -> tuple[bytes, tuple[int, ...]]:
    """Convert a BMP into emblem pixels and a PS1 palette."""
    validate_artwork(original_pixels, original_palette)
    original_palette = tuple(original_palette)
    image = _load_bmp(data)

    if image.mode == "RGB":
        rgb = batched(image.tobytes(), 3, strict=True)
        words = [_bmp_word(color) for color in rgb]
        return _map_pixels(words, original_pixels, original_palette, keep_palette)

    colors = _palette_colors(image)
    indices = image.tobytes()

    if max(indices) >= len(colors):
        raise ValueError("The BMP references an undefined palette entry.")

    original_rgb = [_bmp_rgb(word) for word in original_palette]

    if colors == original_rgb:
        return indices, original_palette

    # Convert the color table once, even when thousands of pixels share a color.
    table = [_bmp_word(color) for color in colors]

    if not keep_palette and len(colors) == 16 and colors[0] == BMP_TRANSPARENT:
        palette = tuple(
            original_palette[i] if color == original_rgb[i] else table[i]
            for i, color in enumerate(colors)
        )
        return indices, palette

    words = [table[index] for index in indices]
    return _map_pixels(words, original_pixels, original_palette, keep_palette)
