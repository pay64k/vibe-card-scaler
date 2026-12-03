"""Local card-library storage and folder selection persistence."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from PIL import Image

from .decklist import DeckCard, normalize_set_code
from .image_engine import UPSCALE_ENGINE_METADATA_KEY
from .limitless_import import fetch_card_image


LIBRARY_CONFIG = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CardSharp" / "library.json"
LIBRARY_CATEGORIES = ("Limitless", "Other")


class CardLibrary:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    def initialize(self) -> None:
        for category in LIBRARY_CATEGORIES:
            (self.root / category / "originals").mkdir(parents=True, exist_ok=True)
            (self.root / category / "upscaled").mkdir(parents=True, exist_ok=True)

    def add_manual_images(self, paths: tuple[Path, ...] | list[Path]) -> tuple[Path, ...]:
        originals = self.root / "Other" / "originals"
        originals.mkdir(parents=True, exist_ok=True)
        known_paths = {
            _file_hash(path): path
            for path in originals.iterdir()
            if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
        }
        added: list[Path] = []
        for source in paths:
            source = source.expanduser()
            if not source.is_file() or source.suffix.lower() not in _IMAGE_SUFFIXES:
                continue
            digest = _file_hash(source)
            if digest in known_paths:
                added.append(known_paths[digest])
                continue
            destination = _unique_path(originals, source.name)
            shutil.copy2(source, destination)
            known_paths[digest] = destination
            added.append(destination)
        return tuple(added)

    def add_limitless_card(self, card: DeckCard) -> Path:
        originals = self.root / "Limitless" / "originals"
        originals.mkdir(parents=True, exist_ok=True)
        number = card.number.zfill(3)
        set_code = normalize_set_code(card.set_code)
        pattern = re.compile(
            rf"_{re.escape(set_code)}_{re.escape(number)}"
            rf"(?:_x\d+)?(?:_\d+)?\.png$",
            re.IGNORECASE,
        )
        for path in originals.iterdir():
            if path.is_file() and pattern.search(path.name) and _is_valid_image(path):
                return path
        return fetch_card_image(card, originals)

    def category_for_source(self, source: Path) -> str:
        resolved_source = source.resolve()
        for category in LIBRARY_CATEGORIES:
            originals = (self.root / category / "originals").resolve()
            if resolved_source.parent == originals:
                return category
        raise ValueError(f"Image is not an original in this card library: {source}")

    def output_directory_for(self, source: Path) -> Path:
        category = self.category_for_source(source)
        return self.root / category / "upscaled"

    def output_path_for(self, source: Path) -> Path:
        return self.output_directory_for(source) / f"{source.stem}_4x.png"

    def contains_upscaled(self, source: Path) -> bool:
        return self.output_path_for(source).exists()

    def remove_upscaled(self, source: Path) -> bool:
        output = self.output_path_for(source)
        if not output.exists():
            return False
        output.unlink()
        return True

    def upscale_mode(self, source: Path) -> str:
        output = self.output_path_for(source)
        if not output.exists():
            return "—"
        try:
            with Image.open(output) as image:
                return image.info.get(UPSCALE_ENGINE_METADATA_KEY, "Unknown")
        except OSError:
            return "Unreadable"


_IMAGE_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}


def load_library_root(config_path: Path = LIBRARY_CONFIG) -> Path | None:
    if not config_path.is_file():
        return None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        root = data["library_root"]
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise OSError(f"Could not read the saved card-library folder: {error}") from error
    if not isinstance(root, str) or not root.strip():
        raise OSError("The saved card-library folder is invalid.")
    return Path(root)


def save_library_root(root: Path, config_path: Path = LIBRARY_CONFIG) -> None:
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = config_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"library_root": str(root)}, indent=2),
            encoding="utf-8",
        )
        temporary.replace(config_path)
    except OSError as error:
        raise OSError(f"Could not save the card-library folder: {error}") from error


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while any(
        existing.is_file() and existing.stem.casefold() == candidate.stem.casefold()
        for existing in directory.iterdir()
    ):
        candidate = directory / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def _is_valid_image(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            image.verify()
        return True
    except OSError:
        return False
