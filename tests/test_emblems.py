"""Test emblem editing and protect the rest of the memory card."""

import struct
from functools import reduce
from io import BytesIO
from operator import xor
from pathlib import Path
from shutil import copyfile

import pytest
from click.testing import CliRunner
from hypothesis import given
from hypothesis import strategies as st
from PIL import Image

from ac1_emblem_tool.bmp import decode_bmp, encode_bmp
from ac1_emblem_tool.card import read_card
from ac1_emblem_tool.cli import cli

FIXTURE = Path(__file__).parent / "fixtures" / "SLUS-01030-1.mcd"


@pytest.fixture
def runner():
    """Run the CLI with plain text output at 80 columns."""
    return CliRunner(catch_exceptions=False, env={"COLUMNS": "80", "FORCE_COLOR": None})


@pytest.fixture
def card(tmp_path):
    """Copy the fixture to a temporary card for each test."""
    return copyfile(FIXTURE, tmp_path / "card.mcd")


def make_fragmented_card(tmp_path, bank_id):
    """Create a pilot save and an emblem bank split across blocks 2 and 9."""
    data = bytearray(128 * 1024)
    data[:2] = b"MC"
    pilot_id = bank_id[:-1] + b"A"

    for slot, state, link, size, name in [
        (1, 0x51, 0xFFFF, 8192, pilot_id),
        (2, 0x51, 8, 16384, bank_id),
        (9, 0x53, 0xFFFF, 0, b""),
    ]:
        frame = bytearray(128)
        struct.pack_into("<B3xIH20s", frame, 0, state, size, link, name)
        frame[-1] = reduce(xor, frame)
        data[slot * 128 : (slot + 1) * 128] = frame

    data[8192:16384] = b"SC\x11\x01" + b"X" * 8188
    data[16384:16388] = b"SC\x11\x02"

    path = tmp_path / "test card.mcd"
    path.write_bytes(data)
    return path


def test_list_shows_only_emblem_banks(runner, card):
    """List should show the empty bank in slot 2 and skip all five pilot saves."""
    result = runner.invoke(cli, ["list", str(card)])

    assert result.exit_code == 0, result.output
    assert result.output.count("Bank slot") == 1
    assert "Bank slot 2 | Armored Core" in result.output
    assert result.output.count("Blank") == 7

    for number in range(1, 8):
        assert f"--slot 2 --emblem {number}" in result.output


def test_list_previews_black_artwork_in_its_own_row(runner, card):
    """A black stripe should appear on the left of emblem 4's preview."""
    pixels = (b"\x01" * 32 + bytes(32)) * 64
    palette = (0, 0x8000) + (0,) * 14

    source, banks = read_card(card)
    card.write_bytes(banks[2].replace_emblem(source, 4, pixels, palette))

    result = runner.invoke(cli, ["list", str(card)])

    assert result.exit_code == 0, result.output
    assert result.output.count("Blank") == 6

    row = next(
        line for line in result.output.splitlines() if "--slot 2 --emblem 4" in line
    )
    preview = row.split("|")[-2]
    middle = len(preview) // 2

    assert preview[:middle].strip()
    assert not preview[middle:].strip()


def test_import_rejects_a_pilot_save(runner, card, tmp_path):
    """Importing into a pilot slot must leave the save untouched."""
    bitmap = tmp_path / "emblem.bmp"
    output = tmp_path / "edited.mcd"
    Image.new("RGB", (64, 64), "red").save(bitmap)

    args = [
        "import",
        str(card),
        str(bitmap),
        "--slot",
        "1",
        "--emblem",
        "1",
        "-o",
        str(output),
    ]
    result = runner.invoke(cli, args)

    assert result.exit_code == 1
    assert "No supported emblem bank" in result.output
    assert not output.exists()
    assert card.read_bytes() == FIXTURE.read_bytes()


@pytest.mark.parametrize("position", range(1, 8))
def test_reimporting_an_unchanged_emblem_preserves_the_card(
    runner, card, tmp_path, position
):
    """Every emblem should survive a round trip without changing a single byte."""
    bitmap = tmp_path / "emblem.bmp"
    output = tmp_path / "copy.mcd"
    selection = ["--slot", "2", "--emblem", str(position)]

    export = runner.invoke(cli, ["export", str(card), str(bitmap), *selection])
    assert export.exit_code == 0, export.output

    args = ["import", str(card), str(bitmap), *selection, "-o", str(output)]
    result = runner.invoke(cli, args)

    assert result.exit_code == 0, result.output
    assert output.read_bytes() == card.read_bytes() == FIXTURE.read_bytes()


def test_import_with_keep_palette_changes_only_pixels_and_checksum(
    runner, card, tmp_path
):
    """The first emblem already has red in its palette."""
    bitmap = tmp_path / "red.bmp"
    output = tmp_path / "edited.mcd"
    Image.new("RGB", (64, 64), "red").save(bitmap)

    args = [
        "import",
        str(card),
        str(bitmap),
        "--slot",
        "2",
        "--emblem",
        "1",
        "--keep-palette",
    ]
    result = runner.invoke(cli, [*args, "-o", str(output)])
    assert result.exit_code == 0, result.output

    # The first emblem is blank and its existing red is palette entry 1.
    expected = bytearray(FIXTURE.read_bytes())
    checksum = 2 * 8192 + 0x200
    image = checksum + 4 + 32
    expected[image : image + 2048] = b"\x11" * 2048
    struct.pack_into("<I", expected, checksum, 3320 + 0x11 * 2048)

    assert output.read_bytes() == expected
    assert card.read_bytes() == FIXTURE.read_bytes()


@pytest.mark.parametrize(
    "bank_id, checksum_offset, sign",
    [
        (b"BASCUS-94182Z", 0x200, 1),
        (b"BESCES-00842Z", 0x200, 1),
        (b"BISLPS-00900Z", 0x200, 1),
        (b"BISLPSP00900Z", 0x200, 1),
        (b"BASLUS-00670Z", 0x200, 1),
        (b"BISLPS-01130Z", 0x200, 1),
        (b"BISLPSP01130Z", 0x200, 1),
        (b"BASLUS-01030Z", 0x180, -1),
        (b"BISLPS-01855Z", 0x180, -1),
        (b"BISLPSP01855Z", 0x180, -1),
    ],
)
def test_import_follows_a_split_emblem_across_the_card(
    runner, tmp_path, bank_id, checksum_offset, sign
):
    """Import should update both blocks and use the game's checksum rule."""
    card = make_fragmented_card(tmp_path, bank_id)
    source = card.read_bytes()
    output = tmp_path / "edited.mcd"

    bitmap = BytesIO()
    Image.new("RGB", (64, 64), "red").save(bitmap, format="BMP")

    args = ["import", str(card), "-", "--slot", "2", "--emblem", "4", "-o", str(output)]
    result = runner.invoke(cli, args, input=bitmap.getvalue())

    assert result.exit_code == 0, result.output
    assert card.read_bytes() == source

    # Emblem four starts in block 2 and continues in block 9.
    expected = bytearray(source)
    checksum = 2 * 8192 + checksum_offset
    palette = checksum + 4 + 3 * 2080
    first = 3 * 8192 - (palette + 32)

    expected[palette + 2] = 31
    expected[palette + 32 : 3 * 8192] = b"\x11" * first
    expected[9 * 8192 : 9 * 8192 + 2048 - first] = b"\x11" * (2048 - first)
    struct.pack_into("<i", expected, checksum, sign * (31 + 2048 * 0x11))

    assert output.read_bytes() == expected


def test_export_never_overwrites_the_source_card(runner, card):
    """Export must refuse the memory card itself as the BMP destination."""
    args = ["export", str(card), str(card), "--slot", "2", "--emblem", "1"]
    result = runner.invoke(cli, args)

    assert result.exit_code == 1
    assert "already exists" in result.output
    assert card.read_bytes() == FIXTURE.read_bytes()


@given(st.binary(min_size=2048, max_size=2048), st.binary(min_size=32, max_size=32))
def test_indexed_round_trip_preserves_indices_and_flags(packed, colors):
    """An indexed BMP should preserve every pixel index and PS1 palette flag."""
    pixels = bytes(index for pair in packed for index in (pair & 15, pair >> 4))
    palette = struct.unpack("<16H", colors)
    data = encode_bmp(pixels, palette)

    with Image.open(BytesIO(data), formats=["BMP"]) as image:
        assert image.tobytes() == pixels

    assert struct.unpack_from("<H", data, 28) == (4,)
    assert decode_bmp(data, bytes(4096), palette) == (pixels, palette)


def test_reducing_colors_keeps_black_visible():
    """Only the transparent half of the gradient should disappear."""
    transparent = bytes.fromhex("ff80fe")
    gradient = bytes(value for red in range(256) for value in (red, 0, 0))
    image = Image.frombytes("RGB", (64, 64), gradient * 8 + transparent * 2048)
    buffer = BytesIO()
    image.save(buffer, format="BMP")

    pixels, palette = decode_bmp(buffer.getvalue(), bytes(4096), (0,) * 16)

    assert len(palette) == 16
    assert palette[0] == 0
    assert all(palette[index] for index in pixels[:2048])
    assert pixels[2048:] == bytes(2048)


@pytest.mark.parametrize("depth", [1, 4, 8, 24, 32])
def test_top_down_bmp_keeps_the_red_pixel_in_the_top_left(depth):
    """The red corner should stay in place and all other pixels should stay transparent."""
    palette = (0, 0x801F) + (0,) * 14
    colors = bytes.fromhex("fe80ff00 0000ff00") if depth <= 8 else b""
    offset = 54 + len(colors)

    if depth <= 8:
        rows = bytes([1 << (8 - depth)]) + bytes(512 * depth - 1)

    else:
        reserved = b"\xff" if depth == 32 else b""
        rows = b"\x00\x00\xff" + reserved + (b"\xfe\x80\xff" + reserved) * 4095

    header = struct.pack("<2sI4xI", b"BM", offset + len(rows), offset)
    info = struct.pack("<IiiHH16xI4x", 40, 64, -64, 1, depth, len(colors) // 4)
    data = header + info + colors + rows

    assert decode_bmp(data, bytes(4096), palette) == (b"\x01" + bytes(4095), palette)


def test_truncated_bmp_does_not_create_a_card(runner, card, tmp_path):
    """A broken BMP must leave the source card alone and create no output."""
    output = tmp_path / "edited.mcd"
    args = ["import", str(card), "-", "--slot", "2", "--emblem", "1", "-o", str(output)]
    result = runner.invoke(cli, args, input=b"BM")

    assert result.exit_code == 1
    assert "Expected a Windows BMP file." in result.output
    assert not output.exists()
    assert card.read_bytes() == FIXTURE.read_bytes()
