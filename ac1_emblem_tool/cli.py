"""Command-line interface for reading and editing emblems."""

import os
from pathlib import Path
from typing import BinaryIO

import click

from .bmp import decode_bmp, encode_bmp
from .card import BANK_EMBLEMS, SAVE_SLOTS, EmblemBank, read_card

OUTPUT_FILE = click.Path(dir_okay=False, readable=False, path_type=Path)
MAX_BMP_SIZE = 16 * 1024 * 1024

card_argument = click.argument(
    "card", type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
slot_option = click.option(
    "--slot",
    type=click.IntRange(SAVE_SLOTS[0], SAVE_SLOTS[-1]),
    required=True,
    help="Bank slot shown by list.",
)

emblem_option = click.option(
    "--emblem",
    type=click.IntRange(BANK_EMBLEMS[0], BANK_EMBLEMS[-1]),
    required=True,
    help="Position within the emblem bank.",
)


class EmblemCLI(click.Group):
    """Report file and format errors once, at the command boundary."""

    def invoke(self, ctx: click.Context):
        """Run the command and report file or format errors through Click."""
        try:
            return super().invoke(ctx)

        except (OSError, ValueError) as error:
            raise click.ClickException(str(error)) from error


@click.group(
    cls=EmblemCLI,
    context_settings={"help_option_names": ["-h", "--help"]},
    epilog="""
    Use a raw 128 KiB card from the US trilogy or Japanese Armored Core (SLPS-00900).
    Run list to find the bank's --slot. Choose --emblem 1 through 7.
    Pilot saves are left unchanged.

    \b
    ac1-emblem-tool list card.mcd
    ac1-emblem-tool export card.mcd emblem.bmp --slot 2 --emblem 4
    ac1-emblem-tool import card.mcd emblem.bmp --slot 2 --emblem 4 -o edited.mcd

    Keep the BMP at 64x64. Use exact RGB #FF80FE for transparent pixels.
    Black stays visible. Choose a new filename for each output.
    """,
)
@click.version_option(package_name="ac1-emblem-tool")
def cli() -> None:
    """Edit Armored Core emblem banks on a copy of a PS1 memory card."""


@cli.command(
    "list",
    epilog=(
        "Use the first number on each bank line for --slot. You can import into "
        "any of the seven positions, including an empty one."
    ),
)
@card_argument
def list_banks(card: Path) -> None:
    """Show the banks on CARD and which emblems are visible."""
    _, banks = read_card(card)

    if not banks:
        click.echo("No supported Armored Core emblem banks found.")
        return

    for slot, bank in banks.items():
        click.echo(
            f"{slot:>2}  {bank.game.title:<18}  {bank.name}  {bank.title}".rstrip()
        )
        visible = ", ".join(map(str, bank.visible_emblems()))

        click.echo(
            f"    Visible artwork in {visible}"
            if visible
            else "    All seven positions are blank."
        )


def _select_bank(path: Path, slot: int) -> tuple[bytes, EmblemBank]:
    """Read the card and find the bank that starts at the chosen slot."""
    card, banks = read_card(path)

    if slot not in banks:
        raise ValueError(
            f"No supported emblem bank starts at slot {slot}. Run list to find a bank."
        )

    return card, banks[slot]


@cli.command("export")
@card_argument
@click.argument("bitmap", type=OUTPUT_FILE)
@slot_option
@emblem_option
def export_emblem(card: Path, bitmap: Path, slot: int, emblem: int) -> None:
    """Export an emblem from CARD to a new 4-bit indexed BITMAP."""
    _, bank = _select_bank(card, slot)
    pixels, palette = bank.artwork(emblem)

    new_file(bitmap, encode_bmp(pixels, palette))
    click.echo(f"Exported 64x64 BMP to {click.format_filename(bitmap)}")


@cli.command(
    "import",
    epilog="""
    Use a 64x64 uncompressed Windows BMP with 1, 4, 8, 24 or 32 bits per pixel.
    Pass - for BITMAP to read from standard input.
    Paint transparent pixels with RGB #FF80FE. Import fits colors to the
    PS1 palette unless you pass --keep-palette.
    """,
)
@card_argument
@click.argument("bitmap", type=click.File("rb"))
@slot_option
@emblem_option
@click.option(
    "-o", "--output", type=OUTPUT_FILE, required=True, help="New card filename."
)
@click.option(
    "--keep-palette", is_flag=True, help="Use only colors already in this emblem."
)
def import_emblem(
    card: Path,
    bitmap: BinaryIO,
    slot: int,
    emblem: int,
    output: Path,
    keep_palette: bool,
) -> None:
    """Import BITMAP into a new copy of CARD."""
    source, bank = _select_bank(card, slot)
    pixels, palette = bank.artwork(emblem)

    data = bitmap.read(MAX_BMP_SIZE + 1)

    if len(data) > MAX_BMP_SIZE:
        raise ValueError("BMP exceeds 16 MiB. Save it as an uncompressed 64x64 bitmap.")

    pixels, palette = decode_bmp(data, pixels, palette, keep_palette)
    updated = bank.replace_emblem(source, emblem, pixels, palette)

    new_file(output, updated)
    click.echo(f"Wrote edited memory card to {click.format_filename(output)}")


def new_file(path: Path, data: bytes | bytearray) -> None:
    """Write a new file and remove it if the write fails."""
    # Exclusive creation works on removable media as well as local disks.
    # Close before cleanup so a failed write can also be removed on Windows.
    try:
        out = path.open("xb")

    except FileExistsError:
        raise ValueError(
            f"output already exists: {path}. Choose a new filename."
        ) from None

    try:
        with out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())

    except BaseException:
        path.unlink(missing_ok=True)
        raise
