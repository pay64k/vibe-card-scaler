import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from cardsharp.decklist import DeckCard
from cardsharp.limitless_import import (
    CardImageFetchError,
    fetch_card_image,
    full_size_image_url,
)


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 6), "white").save(buffer, format="PNG")
    return buffer.getvalue()


class FakeResponse(io.BytesIO):
    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


class LimitlessImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.card = DeckCard(4, "Duskull", "PRE", "35")

    def test_full_size_url_omits_thumbnail_suffix(self) -> None:
        self.assertEqual(
            full_size_image_url(self.card),
            "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/"
            "tpci/PRE/PRE_035_R_EN.png",
        )

    def test_promo_alias_fetch_uses_svp_url_and_filename(self) -> None:
        card = DeckCard(1, "Promo Card", "PR-SV", "12")

        with tempfile.TemporaryDirectory() as directory:
            response = FakeResponse(png_bytes())
            with patch(
                "cardsharp.limitless_import.urllib.request.urlopen",
                return_value=response,
            ) as urlopen:
                path = fetch_card_image(card, Path(directory))

            self.assertEqual(path.name, "Promo_Card_SVP_012.png")
            self.assertEqual(
                urlopen.call_args.args[0].full_url,
                "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/"
                "tpci/SVP/SVP_012_R_EN.png",
            )

    def test_fetch_saves_png_and_reuses_valid_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            response = FakeResponse(png_bytes())
            with patch("cardsharp.limitless_import.urllib.request.urlopen", return_value=response) as urlopen:
                path = fetch_card_image(self.card, Path(directory))
                reused_path = fetch_card_image(self.card, Path(directory))

            self.assertEqual(path.name, "Duskull_PRE_035.png")
            self.assertEqual(reused_path, path)
            self.assertEqual(urlopen.call_count, 1)
            requested_url = urlopen.call_args.args[0].full_url
            self.assertTrue(requested_url.endswith("PRE_035_R_EN.png"))
            self.assertFalse(requested_url.endswith("_LG.png"))
            with Image.open(path) as image:
                self.assertEqual(image.size, (4, 6))

    def test_rejects_non_png_response(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "cardsharp.limitless_import.urllib.request.urlopen",
                return_value=FakeResponse(b"not an image"),
            ):
                with self.assertRaisesRegex(CardImageFetchError, "invalid"):
                    fetch_card_image(self.card, Path(directory))

    def test_invalid_filename_collision_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "Duskull_PRE_035.png"
            original.write_bytes(b"keep this file")
            with patch(
                "cardsharp.limitless_import.urllib.request.urlopen",
                return_value=FakeResponse(png_bytes()),
            ):
                path = fetch_card_image(self.card, root)

            self.assertEqual(original.read_bytes(), b"keep this file")
            self.assertEqual(path.name, "Duskull_PRE_035_2.png")


if __name__ == "__main__":
    unittest.main()
