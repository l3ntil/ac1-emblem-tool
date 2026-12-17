"""Read raw PlayStation cards and edit Armored Core emblem banks."""

import struct
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from functools import reduce
from itertools import batched
from operator import xor
from pathlib import Path

BLOCK = 8192
CARD_SIZE = 16 * BLOCK
FRAME_SIZE = 128
SAVE_SLOTS = range(1, 16)
FIRST_BLOCK = 0x51
MIDDLE_BLOCK = 0x52
LAST_BLOCK = 0x53
END_OF_CHAIN = 0xFFFF

SIDE = 64
IMAGE_SIZE = SIDE * SIDE // 2
PALETTE = struct.Struct("<16H")
CHECKSUM = struct.Struct("<I")
BANK_RECORD = PALETTE.size + IMAGE_SIZE
BANK_EMBLEMS = range(1, 8)


@dataclass(frozen=True)
class Game:
    """Location and direction of the bank checksum adjustment."""

    title: str
    checksum_at: int
    checksum_sign: int


AC1 = Game("Armored Core", 0x200, 1)
PROJECT_PHANTASMA = Game("Project Phantasma", 0x200, 1)
MASTER_OF_ARENA = Game("Master of Arena", 0x180, -1)

# Accept both Japanese serial separators, but only the Z suffix denotes a bank.
BANK_GAMES = {
    "BASCUS-94182Z": AC1,
    "BESCES-00842Z": AC1,
    "BISLPS-00900Z": AC1,
    "BISLPSP00900Z": AC1,
    "BASLUS-00670Z": PROJECT_PHANTASMA,
    "BISLPS-01130Z": PROJECT_PHANTASMA,
    "BISLPSP01130Z": PROJECT_PHANTASMA,
    "BASLUS-01030Z": MASTER_OF_ARENA,
    "BISLPS-01855Z": MASTER_OF_ARENA,
    "BISLPSP01855Z": MASTER_OF_ARENA,
}


def validate_artwork(pixels: bytes, palette: tuple[int, ...]) -> None:
    """Check the pixel indices and palette entries for a valid emblem."""
    if len(pixels) != SIDE * SIDE or not all(0 <= index < 16 for index in pixels):
        raise ValueError("An emblem requires 4,096 palette indices from 0 to 15.")

    if len(palette) != 16 or not all(0 <= word <= 0xFFFF for word in palette):
        raise ValueError("An emblem requires sixteen 16-bit palette words.")


@dataclass(frozen=True)
class EmblemBank:
    """Seven emblems stored across two blocks in directory order."""

    name: str
    game: Game
    blocks: tuple[int, ...]
    title: str
    payload: bytes

    def offsets(self, emblem: int) -> tuple[int, int]:
        """Find where the emblem's pixels and palette start in the bank."""
        if emblem not in BANK_EMBLEMS:
            raise ValueError("select a bank emblem with --emblem 1 through 7")

        first = self.game.checksum_at + CHECKSUM.size
        palette = first + (emblem - 1) * BANK_RECORD
        return palette + PALETTE.size, palette

    def artwork(self, emblem: int) -> tuple[bytes, tuple[int, ...]]:
        """Return the emblem's pixel indices and all 16 palette words."""
        image, palette = self.offsets(emblem)
        pixels = bytearray()

        # PS1 stores the left pixel in the low nibble, BMP in the high nibble.
        for pair in self.payload[image : image + IMAGE_SIZE]:
            pixels.extend((pair & 15, pair >> 4))

        return bytes(pixels), PALETTE.unpack_from(self.payload, palette)

    def replace_emblem(
        self, card: bytes, emblem: int, pixels: bytes, colors: tuple[int, ...]
    ) -> bytearray:
        """Update one emblem and its bank checksum on a copy of the card."""
        image, palette = self.offsets(emblem)
        validate_artwork(pixels, colors)

        payload = bytearray(self.payload)
        packed = bytes(
            left | right << 4 for left, right in batched(pixels, 2, strict=True)
        )
        payload[image : image + IMAGE_SIZE] = packed
        PALETTE.pack_into(payload, palette, *colors)

        # Only these two regions changed. A delta retains each game's checksum
        # seed and includes any original checksummed data outside the artwork.
        delta = sum(payload) - sum(self.payload)
        offset = self.game.checksum_at
        (stored,) = CHECKSUM.unpack_from(payload, offset)
        updated = stored + self.game.checksum_sign * delta
        CHECKSUM.pack_into(payload, offset, updated & 0xFFFFFFFF)

        result = bytearray(card)

        for index, block in enumerate(self.blocks):
            result[_block_slice(block)] = payload[_block_slice(index)]

        return result


def _frame(card: bytes, slot: int) -> bytes:
    """Read the directory frame for one slot."""
    start = slot * FRAME_SIZE
    return card[start : start + FRAME_SIZE]


def directory_chain(card: bytes, start: int) -> tuple[int, ...]:
    """Follow and validate the linked blocks of a save."""
    chain = []
    slot = start

    while slot in SAVE_SLOTS and slot not in chain:
        frame = _frame(card, slot)
        (link,) = struct.unpack_from("<H", frame, 8)
        expected = FIRST_BLOCK

        if chain:
            expected = LAST_BLOCK if link == END_OF_CHAIN else MIDDLE_BLOCK

        if frame[0] != expected or reduce(xor, frame):
            raise ValueError(f"invalid directory frame at block {slot}")

        chain.append(slot)

        if link == END_OF_CHAIN:
            return tuple(chain)

        # Directory links are zero-based, while data blocks start at one.
        slot = link + 1

    raise ValueError(f"invalid block chain starting at {start}")


def _directory_entries(card: bytes) -> Iterator[tuple[bytes, tuple[int, ...]]]:
    """List active saves and reject any that share blocks."""
    used = set()

    for slot in SAVE_SLOTS:
        frame = _frame(card, slot)

        if frame[0] != FIRST_BLOCK:
            continue

        blocks = directory_chain(card, slot)

        if used.intersection(blocks):
            raise ValueError(
                f"multiple active saves claim a block in slot {slot}'s chain"
            )

        used.update(blocks)
        yield frame, blocks


def _save_title(payload: bytes) -> str:
    """Decode the save title and remove unprintable characters."""
    title = payload[4:68].partition(b"\0")[0].decode("shift_jis", errors="replace")

    # PS1 saves often store English letters and spaces at full width.
    normalized = unicodedata.normalize("NFKC", title)

    return "".join(char for char in normalized if char.isprintable()).strip()


def _block_slice(block: int) -> slice:
    """Return the byte range for one memory card block."""
    return slice(block * BLOCK, (block + 1) * BLOCK)


def _read_bank(card: bytes, frame: bytes, blocks: tuple[int, ...]) -> EmblemBank | None:
    """Read a supported emblem bank and skip other saves."""
    name = frame[10:30].partition(b"\0")[0].decode("ascii", errors="replace")
    game = BANK_GAMES.get(name)

    if game is None:
        return None

    (size,) = struct.unpack_from("<I", frame, 4)
    payload = b"".join(card[_block_slice(block)] for block in blocks)

    if (
        len(blocks) != 2
        or size != 2 * BLOCK
        or not payload.startswith(b"SC")
        or payload[3] != 2
    ):
        raise ValueError(
            f"unexpected emblem bank structure for {name} at block {blocks[0]}"
        )

    return EmblemBank(name, game, blocks, _save_title(payload), payload)


def read_card(path: Path) -> tuple[bytes, dict[int, EmblemBank]]:
    """Read the card and find supported emblem banks by slot."""
    with path.open("rb") as stream:
        card = stream.read(CARD_SIZE + 1)

    if len(card) != CARD_SIZE:
        raise ValueError("expected a raw 128 KiB memory card (.mcd or .mcr)")

    if not card.startswith(b"MC"):
        raise ValueError("invalid raw PlayStation memory card header")

    banks = {}

    for frame, blocks in _directory_entries(card):
        bank = _read_bank(card, frame, blocks)

        if bank is not None:
            banks[blocks[0]] = bank

    return card, banks
