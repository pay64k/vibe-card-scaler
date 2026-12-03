"""Limitless-style decklist parsing and card-row normalization."""

from __future__ import annotations

import re
from dataclasses import dataclass


_CARD_LINE = re.compile(
    r"^\s*(\d+)\s+(.+?)\s+([A-Za-z0-9]{2,6}(?:-[A-Za-z0-9]{2,6})?)\s+"
    r"(\d{1,4}[A-Za-z]?)\s*$"
)
_SECTION_LINE = re.compile(r"^[^:]+:\s*\d+\s*$")
_SET_CODE_ALIASES = {"PR-SV": "SVP"}


def normalize_set_code(set_code: str) -> str:
    normalized = set_code.upper()
    return _SET_CODE_ALIASES.get(normalized, normalized)


class DeckListError(ValueError):
    pass


@dataclass(frozen=True)
class DeckCard:
    quantity: int
    name: str
    set_code: str
    number: str

    @property
    def key(self) -> tuple[str, str]:
        return self.set_code, self.number

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.set_code} {self.number})"


def parse_decklist(text: str) -> list[DeckCard]:
    """Parse Limitless-style quantity/name/set/number rows, merging duplicate cards."""
    cards: dict[tuple[str, str], DeckCard] = {}
    invalid_lines: list[str] = []

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#") or _SECTION_LINE.fullmatch(line):
            continue
        match = _CARD_LINE.fullmatch(line)
        if not match:
            invalid_lines.append(f"Line {line_number}: {line}")
            continue

        quantity = int(match.group(1))
        if not 1 <= quantity <= 99:
            invalid_lines.append(f"Line {line_number}: quantity must be between 1 and 99.")
            continue

        name = match.group(2).strip()
        set_code = normalize_set_code(match.group(3))
        number = match.group(4).upper()
        if number.isdigit():
            number = str(int(number))
        key = (set_code, number.upper())
        existing = cards.get(key)
        if existing:
            total_quantity = existing.quantity + quantity
            if total_quantity > 99:
                invalid_lines.append(f"Line {line_number}: combined quantity for a card exceeds 99.")
                continue
            cards[key] = DeckCard(
                total_quantity,
                existing.name,
                existing.set_code,
                existing.number,
            )
        else:
            cards[key] = DeckCard(quantity, name, set_code, number)

    if invalid_lines:
        details = "\n".join(invalid_lines[:10])
        extra = len(invalid_lines) - 10
        if extra > 0:
            details += f"\n…and {extra} more invalid line(s)."
        raise DeckListError(f"Could not parse every decklist line:\n{details}")
    if not cards:
        raise DeckListError("No card rows found. Paste a decklist with quantity, name, set, and number.")

    return list(cards.values())
