import tempfile
import unittest
from pathlib import Path

from PIL import Image

from cardsharp.image_engine import (
    Engine,
    SCALE_FACTOR,
    TRADITIONAL_ENGINES,
    UPSCALE_ENGINE_METADATA_KEY,
    choose_output_path,
    upscale_file,
    upscale_image,
)


class UpscaleImageTests(unittest.TestCase):
    def test_all_engines_return_fixed_four_times_dimensions(self) -> None:
        source = Image.new("RGB", (13, 9), (120, 80, 40))

        for engine in TRADITIONAL_ENGINES:
            with self.subTest(engine=engine):
                result = upscale_image(source, engine)
                self.assertEqual(result.size, (13 * SCALE_FACTOR, 9 * SCALE_FACTOR))

    def test_alpha_channel_is_preserved(self) -> None:
        source = Image.new("RGBA", (4, 3), (255, 0, 0, 128))

        result = upscale_image(source, Engine.DETAIL)

        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(result.getpixel((0, 0))[3], 128)

    def test_file_export_is_png_and_uses_collision_safe_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "card.jpg"
            output_dir = root / "output"
            output_dir.mkdir()
            Image.new("RGB", (8, 6), "white").save(source_path)
            first_output = choose_output_path(output_dir, source_path)
            first_output.write_bytes(b"keep existing output")

            second_output = choose_output_path(output_dir, source_path)
            original_size = upscale_file(source_path, second_output, Engine.DETAIL)

            self.assertEqual(first_output.name, "card_4x.png")
            self.assertEqual(second_output.name, "card_4x_2.png")
            self.assertEqual(first_output.read_bytes(), b"keep existing output")
            self.assertEqual(original_size, (8, 6))
            with Image.open(second_output) as result:
                self.assertEqual(result.format, "PNG")
                self.assertEqual(result.size, (32, 24))

    def test_file_export_uses_exif_oriented_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "rotated.jpg"
            output_path = root / "rotated_4x.png"
            image = Image.new("RGB", (8, 6), "white")
            exif = image.getexif()
            exif[274] = 6
            image.save(source_path, exif=exif)

            original_size = upscale_file(source_path, output_path, Engine.DETAIL)

            self.assertEqual(original_size, (6, 8))
            with Image.open(output_path) as result:
                self.assertEqual(result.size, (24, 32))

    def test_file_export_records_upscaling_engine_in_png_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "card.png"
            output_path = root / "card_4x.png"
            Image.new("RGB", (4, 3), "white").save(source_path)

            upscale_file(source_path, output_path, Engine.DETAIL)

            with Image.open(output_path) as result:
                self.assertEqual(
                    result.info[UPSCALE_ENGINE_METADATA_KEY],
                    Engine.DETAIL.value,
                )


if __name__ == "__main__":
    unittest.main()
