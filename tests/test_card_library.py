import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from cardsharp.card_library import CardLibrary, load_library_root, save_library_root
from cardsharp.decklist import DeckCard


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 6), "white").save(buffer, format="PNG")
    return buffer.getvalue()


class FakeResponse(io.BytesIO):
    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


class CardLibraryTests(unittest.TestCase):
    def test_limitless_card_is_downloaded_once_and_upscaled_path_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = CardLibrary(Path(directory) / "library")
            library.initialize()
            with patch(
                "cardsharp.limitless_import.urllib.request.urlopen",
                return_value=FakeResponse(png_bytes()),
            ) as urlopen:
                first = library.add_limitless_card(DeckCard(4, "Duskull", "PRE", "35"))
                second = library.add_limitless_card(DeckCard(2, "Duskull", "PRE", "035"))

            self.assertEqual(first, second)
            self.assertEqual(urlopen.call_count, 1)
            output = library.output_path_for(first)
            self.assertEqual(output.parent, Path(directory) / "library" / "Limitless" / "upscaled")
            self.assertFalse(library.contains_upscaled(first))
            self.assertEqual(library.upscale_mode(first), "—")
            output.write_bytes(png_bytes())
            self.assertTrue(library.contains_upscaled(first))
            self.assertEqual(library.upscale_mode(first), "Unknown")
            self.assertTrue(library.remove_upscaled(first))
            self.assertFalse(library.contains_upscaled(first))
            self.assertEqual(library.upscale_mode(first), "—")
            self.assertFalse(library.remove_upscaled(first))

    def test_manual_images_are_copied_and_identical_files_are_not_repeated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.png"
            source.write_bytes(png_bytes())
            library = CardLibrary(root / "library")
            library.initialize()

            first = library.add_manual_images([source])
            repeated = library.add_manual_images([source])

            self.assertEqual(len(first), 1)
            self.assertEqual(first[0].parent, root / "library" / "Other" / "originals")
            self.assertEqual(repeated, first)
            self.assertEqual(first[0].read_bytes(), source.read_bytes())

    def test_limitless_import_reuses_previous_quantity_named_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = CardLibrary(Path(directory) / "library")
            originals = library.root / "Limitless" / "originals"
            originals.mkdir(parents=True)
            legacy = originals / "Duskull_PRE_035_x4.png"
            legacy.write_bytes(png_bytes())

            with patch("cardsharp.limitless_import.urllib.request.urlopen") as urlopen:
                result = library.add_limitless_card(DeckCard(2, "Duskull", "PRE", "35"))

            self.assertEqual(result, legacy)
            urlopen.assert_not_called()

    def test_library_root_is_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "settings" / "library.json"
            root = Path(directory) / "Cards"

            self.assertIsNone(load_library_root(config))
            save_library_root(root, config)

            self.assertEqual(load_library_root(config), root)


if __name__ == "__main__":
    unittest.main()
