"""Command-line worker for CPU Real-ESRGAN inference."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def _build_model(block_count: int) -> Any:
    import torch
    from torch import nn
    from torch.nn import functional as functional

    class ResidualDenseBlock(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.conv1 = nn.Conv2d(64, 32, 3, 1, 1)
            self.conv2 = nn.Conv2d(96, 32, 3, 1, 1)
            self.conv3 = nn.Conv2d(128, 32, 3, 1, 1)
            self.conv4 = nn.Conv2d(160, 32, 3, 1, 1)
            self.conv5 = nn.Conv2d(192, 64, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

        def forward(self, value: Any) -> Any:
            x1 = self.lrelu(self.conv1(value))
            x2 = self.lrelu(self.conv2(torch.cat((value, x1), 1)))
            x3 = self.lrelu(self.conv3(torch.cat((value, x1, x2), 1)))
            x4 = self.lrelu(self.conv4(torch.cat((value, x1, x2, x3), 1)))
            x5 = self.conv5(torch.cat((value, x1, x2, x3, x4), 1))
            return x5 * 0.2 + value

    class RRDB(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.rdb1 = ResidualDenseBlock()
            self.rdb2 = ResidualDenseBlock()
            self.rdb3 = ResidualDenseBlock()

        def forward(self, value: Any) -> Any:
            output = self.rdb1(value)
            output = self.rdb2(output)
            output = self.rdb3(output)
            return output * 0.2 + value

    class RRDBNet(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.conv_first = nn.Conv2d(3, 64, 3, 1, 1)
            self.body = nn.Sequential(*(RRDB() for _ in range(block_count)))
            self.conv_body = nn.Conv2d(64, 64, 3, 1, 1)
            self.conv_up1 = nn.Conv2d(64, 64, 3, 1, 1)
            self.conv_up2 = nn.Conv2d(64, 64, 3, 1, 1)
            self.conv_hr = nn.Conv2d(64, 64, 3, 1, 1)
            self.conv_last = nn.Conv2d(64, 3, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

        def forward(self, value: Any) -> Any:
            features = self.conv_first(value)
            body_features = self.conv_body(self.body(features))
            features = features + body_features
            features = self.lrelu(
                self.conv_up1(functional.interpolate(features, scale_factor=2, mode="nearest"))
            )
            features = self.lrelu(
                self.conv_up2(functional.interpolate(features, scale_factor=2, mode="nearest"))
            )
            return self.conv_last(self.lrelu(self.conv_hr(features)))

    return RRDBNet()


def _load_model(model_name: str, weights_path: Path, block_count: int) -> Any:
    import torch

    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    model = _build_model(block_count)
    checkpoint = torch.load(weights_path, map_location="cpu", weights_only=True)
    parameters = checkpoint.get("params_ema", checkpoint.get("params"))
    if parameters is None:
        raise ValueError(f"{model_name} checkpoint has no model parameters.")
    model.load_state_dict(parameters, strict=True)
    model.eval()
    model.to(torch.device("cpu"))
    return model


def _upscale_image(model: Any, input_path: Path, output_path: Path) -> None:
    import numpy as np
    import torch
    from PIL import Image

    with Image.open(input_path) as image:
        rgb = image.convert("RGB")
        source = np.asarray(rgb, dtype=np.uint8).copy()

    height, width = source.shape[:2]
    input_tensor = torch.from_numpy(source).permute(2, 0, 1).unsqueeze(0).float().div_(255)
    result = np.empty((height * 4, width * 4, 3), dtype=np.uint8)
    tile_size = 128
    tile_padding = 10

    with torch.inference_mode():
        for top in range(0, height, tile_size):
            for left in range(0, width, tile_size):
                bottom = min(top + tile_size, height)
                right = min(left + tile_size, width)
                padded_top = max(top - tile_padding, 0)
                padded_left = max(left - tile_padding, 0)
                padded_bottom = min(bottom + tile_padding, height)
                padded_right = min(right + tile_padding, width)
                tile = input_tensor[
                    :,
                    :,
                    padded_top:padded_bottom,
                    padded_left:padded_right,
                ]
                output_tile = model(tile)[0].clamp_(0, 1).mul_(255).round().byte()
                output_array = output_tile.permute(1, 2, 0).contiguous().numpy()
                crop_top = (top - padded_top) * 4
                crop_left = (left - padded_left) * 4
                crop_bottom = crop_top + (bottom - top) * 4
                crop_right = crop_left + (right - left) * 4
                result[top * 4:bottom * 4, left * 4:right * 4] = output_array[
                    crop_top:crop_bottom,
                    crop_left:crop_right,
                ]

    Image.fromarray(result).save(output_path, format="PNG")


def main() -> int:
    if len(sys.argv) != 4:
        raise SystemExit("Expected model name, weight path, and residual-block count.")
    model_name = sys.argv[1]
    weights_path = Path(sys.argv[2])
    try:
        block_count = int(sys.argv[3])
        model = _load_model(model_name, weights_path, block_count)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(json.dumps({"ready": False, "error": str(error)}), flush=True)
        return 1

    print(json.dumps({"ready": True, "device": "CPU"}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if request.get("command") == "stop":
                break
            input_path = Path(request["input"])
            output_path = Path(request["output"])
            _upscale_image(model, input_path, output_path)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            print(json.dumps({"ok": False, "error": str(error)}), flush=True)
        else:
            print(json.dumps({"ok": True}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
