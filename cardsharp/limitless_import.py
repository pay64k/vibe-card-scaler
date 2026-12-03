"""Full-size card image URL construction and local downloads."""

from __future__ import annotations

import io
import re
import urllib.request
from pathlib import Path
from typing import Protocol

from PIL import Image

from .decklist import DeckCard, normalize_set_code


IMAGE_BASE_URL = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpci"
MAX_CARD_IMAGE_BYTES = 16 * 1024 * 1024


class CardImageFetchError(RuntimeError):
    pass


class BinaryResponse(Protocol):
    def read(self, size: int = -1) -> bytes: ...


def full_size_image_url(card: DeckCard) -> str:
    """Build the English full-size image URL; never request the _LG thumbnail."""
    image_number = card.number.zfill(3)
    set_code = normalize_set_code(card.set_code)
    return f"{IMAGE_BASE_URL}/{set_code}/{set_code}_{image_number}_R_EN.png"


def fetch_card_image(card: DeckCard, output_directory: Path) -> Path:
    """Download and save one distinct card image, reusing an existing valid file."""
    output_directory.mkdir(parents=True, exist_ok=True)
    image_number = card.number.zfill(3)
    set_code = normalize_set_code(card.set_code)
    name = re.sub(r"[^A-Za-z0-9-]+", "_", card.name).strip("_") or "card"
    stem = f"{name}_{set_code}_{image_number}"
    output_path = _available_output_path(output_directory, stem)
    if output_path.exists():
        return output_path

    url = full_size_image_url(card)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "CardSharp/1.0 (local deck testing)",
            "Accept": "image/png",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = _read_limited(response)
    except (OSError, ValueError) as error:
        raise CardImageFetchError(f"Could not fetch the full-size image: {error}") from error

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG":
                raise CardImageFetchError("The card image URL did not return a PNG.")
            image.verify()
    except OSError as error:
        raise CardImageFetchError(f"The downloaded card image is invalid: {error}") from error

    created_output = False
    try:
        output = output_path.open("xb")
        created_output = True
        with output:
            output.write(data)
    except FileExistsError:
        return _available_output_path(output_directory, stem, reuse_existing=True)
    except OSError:
        if created_output:
            try:
                output_path.unlink()
            except FileNotFoundError:
                pass
        raise

    return output_path


def _read_limited(response: BinaryResponse) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(min(64 * 1024, MAX_CARD_IMAGE_BYTES + 1 - total))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > MAX_CARD_IMAGE_BYTES:
            raise CardImageFetchError("The card image exceeded the 16 MB download limit.")
        chunks.append(chunk)


def _available_output_path(
    output_directory: Path,
    stem: str,
    reuse_existing: bool = True,
) -> Path:
    base = output_directory / f"{stem}.png"
    if not base.exists():
        return base
    if reuse_existing and _is_valid_png(base):
        return base

    counter = 2
    while True:
        candidate = output_directory / f"{stem}_{counter}.png"
        if not candidate.exists():
            return candidate
        if reuse_existing and _is_valid_png(candidate):
            return candidate
        counter += 1


def _is_valid_png(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            if image.format != "PNG" or image.width <= 0 or image.height <= 0:
                return False
            image.verify()
            return True
    except OSError:
        return False
