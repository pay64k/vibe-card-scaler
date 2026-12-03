# CardSharp

A local Windows desktop app for preparing card images for print. Choose local images or paste a Limitless-style decklist to fetch card art, select an AI model or traditional resampling method, and save PNGs at a fixed 4× scale. Images and upscaled results are kept in a local card library.

## Run

Requires Python 3.10 or newer and Tk support in the Python installation.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m cardsharp
```

Application code is grouped in `cardsharp/`; root `app.py` remains available as a compatibility launcher. Tests live in `tests/` and can be run with:

```powershell
python -m unittest discover -s tests -v
```

If [just](https://just.systems/) is installed, `just run`, `just test`, `just check`, and `just build` provide the corresponding workflows.

## Engines

- **Detail (Lanczos + sharpening)** — high-quality downsampling filter with a light sharpening pass; the default for card artwork.
- **Smooth (Bicubic + sharpening)** — softer interpolation with a lighter sharpening pass.
- **Pixel art (Nearest neighbor)** — preserves hard pixel edges; not recommended for ordinary card scans.
- **AI (Real-ESRGAN · General)** — general-purpose AI super-resolution for card artwork.
- **AI (Real-ESRGAN · Anime)** — an illustration/anime-focused model for stylized artwork.

The first three options are traditional filters; they do not synthesize missing detail. Real-ESRGAN uses AI to infer image detail and can alter small printed text, symbols, or fine artwork. Inspect AI outputs before printing.

### Install AI engines

Select **Install CPU AI** in the settings and confirm. CardSharp installs a CPU-only PyTorch runtime in an isolated virtual environment and downloads the official Real-ESRGAN General and Anime 4× weights. The combined download is about 220 MB and is SHA-256 verified. Installation is stored under `%LOCALAPPDATA%\CardSharp\ai`; after setup, inference uses the CPU and does not require Vulkan or a capable GPU. Images remain local, and the models run offline after installation. CPU inference can be slower than GPU upscaling, especially for large batches.

The CPU AI installer requires Python 3.11–3.15. Traditional filters continue to work with Python 3.10 or newer.

The model weights and RRDB architecture are from [xinntao/Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN); their BSD 3-Clause license is reproduced in [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md). Neither weights nor PyTorch are bundled with CardSharp.

## Files and output

PNG, JPEG, WebP, BMP, TIFF, and GIF images are supported. Each output is a PNG named `<original>_4x.png` in the selected output folder. Existing files are never overwritten; a numeric suffix is added when needed. The output preserves transparency and an embedded ICC profile when present.

The target dimensions are always four times the EXIF-oriented source dimensions. No source images are modified. See [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) for third-party license information.

## Import a decklist

The first time CardSharp starts, choose a folder for the card library. The choice is saved for later launches. The library separates `Limitless` and `Other` cards, and each category contains `originals` and `upscaled` folders. Use **Browse library** in the app to preview cards and check their upscale status, or **Reveal folder** to open the library in Explorer.

Select **Paste decklist** and paste rows in `quantity card name SET number` format. Standard section headings such as `Pokémon: 23`, `Trainer: 32`, and `Energy: 5` are accepted. Duplicate set/card-number rows are combined, but quantities are not included in card filenames. The promo set code `PR-SV` is normalized to `SVP` when fetching card art. CardSharp requests the full-size English PNG from the Limitless CDN (for example, `PRE_035_R_EN.png`), not the smaller `_LG.png` thumbnail. A card already in the Limitless library is reused rather than downloaded again.

Use **Add images** to copy hand-picked originals into the `Other` library. Identical images already in that category are not copied again. Imports add originals to the queue but **do not upscale them**; press **Upscale at 4×** when ready. Each original is upscaled into its category's `upscaled` folder, and an existing upscale is skipped on future runs. The pasted list is parsed locally and is not uploaded as a decklist.
