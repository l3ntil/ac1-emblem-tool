"""Display the emblems on a memory card."""

from itertools import batched

from PIL import Image, ImageOps
from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich_pixels import Pixels

from .bmp import emblem_image
from .card import BANK_EMBLEMS, EmblemBank

MAX_PREVIEW_SIZE = 28
SHADES = "@%#*+=-:."


def _text_preview(image: Image.Image, size: int) -> Text:
    """Draw the emblem in ASCII and leave transparent pixels blank."""
    small = image.resize((size, size // 2), Image.Resampling.BOX)
    alpha = small.getchannel("A")
    gray = ImageOps.autocontrast(small.convert("L"), mask=alpha)

    symbols = (
        SHADES[value * len(SHADES) // 256] if visible else " "
        for value, visible in zip(gray.tobytes(), alpha.tobytes(), strict=True)
    )
    rows = batched(symbols, size, strict=True)

    return Text("\n".join("".join(row) for row in rows))


def _preview(image: Image.Image, size: int, console: Console) -> Pixels | Text:
    """Show a blank label or draw the emblem in color or ASCII."""
    if image.getbbox() is None:
        return Text("Blank".center(size), style="dim")

    if not console.color_system or console.no_color or console.options.ascii_only:
        return _text_preview(image, size)

    # A gray background keeps black artwork visible.
    small = image.resize((size, size), Image.Resampling.LANCZOS)
    background = Image.new("RGB", small.size, "#667085")
    background.paste(small, mask=small.getchannel("A"))

    return Pixels.from_image(background)


def _table_layout(width: int) -> tuple[int, bool]:
    """Choose the preview size and whether the selection flags fit."""
    # The two text columns, padding and borders take 36 columns.
    if width >= MAX_PREVIEW_SIZE + 36:
        return MAX_PREVIEW_SIZE, True

    # Without flags we need 13 columns. Each terminal row holds two pixel rows.
    available = width - 13
    size = max(8, min(MAX_PREVIEW_SIZE, available // 2 * 2))

    return size, False


def _bank_table(slot: int, bank: EmblemBank, console: Console) -> Table:
    """Show each emblem and the flags that select it."""
    size, show_flags = _table_layout(console.width)
    rounded = console.is_terminal and not console.options.ascii_only

    table = Table(
        box=box.ROUNDED if rounded else box.ASCII,
        border_style="dim cyan",
        header_style="bold",
        show_lines=True,
    )
    table.add_column("Emblem", justify="center", vertical="middle", style="bold")

    if show_flags:
        table.add_column("Selection", vertical="middle", style="cyan")

    # Center only the labels. Spaces in ASCII artwork represent transparent pixels.
    table.add_column("Preview".center(size), width=size)

    for number in BANK_EMBLEMS:
        image = emblem_image(*bank.artwork(number)).convert("RGBA")
        flags = [f"--slot {slot} --emblem {number}"] if show_flags else []
        table.add_row(str(number), *flags, _preview(image, size, console))

    return table


def show_banks(banks: dict[int, EmblemBank]) -> None:
    """Print a separate table for each bank on the card."""
    console = Console(highlight=False)

    for index, (slot, bank) in enumerate(banks.items()):
        if index:
            console.print()

        heading = Text(f"Bank slot {slot}", "bold cyan")
        heading.append(f" | {bank.game.title}", "bold")

        console.print(heading, no_wrap=True, overflow="crop")
        console.print(_bank_table(slot, bank, console))
