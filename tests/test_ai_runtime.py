import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from cardsharp.cpu_runtime import AIEngineError, AIInferenceSession, OperationCancelled, WEIGHTS
from cardsharp.image_engine import Engine, SCALE_FACTOR, upscale_file


class FakeStdout:
    def __init__(self) -> None:
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.lines.put('{"ready":true,"device":"CPU"}\n')

    def __iter__(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line


class FakeStdin:
    def __init__(self, process: "FakeProcess") -> None:
        self.process = process

    def write(self, line: str) -> int:
        request = json.loads(line)
        if request.get("command") == "stop":
            self.process.returncode = 0
            self.process.stdout.lines.put(None)
        else:
            with Image.open(request["input"]) as source:
                source.resize(
                    (source.width * SCALE_FACTOR, source.height * SCALE_FACTOR),
                    Image.Resampling.NEAREST,
                ).save(request["output"])
            self.process.stdout.lines.put('{"ok":true}\n')
        return len(line)

    @staticmethod
    def flush() -> None:
        return None


class FakeProcess:
    def __init__(self, command: list[str], **_kwargs: object) -> None:
        self.command = command
        self.stdout = FakeStdout()
        self.stdin = FakeStdin(self)
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: int | None = None) -> int:
        return self.returncode or 0

    def terminate(self) -> None:
        self.returncode = -1
        self.stdout.lines.put(None)

    def kill(self) -> None:
        self.terminate()


class AIUpscaleTests(unittest.TestCase):
    def _create_runtime(self, root: Path) -> None:
        (root / "runtime.ready").write_text("backend=cpu", encoding="ascii")
        python = root / "venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
        for filename, _url, _size, _digest, _blocks in WEIGHTS.values():
            path = root / "models" / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def test_cpu_session_runs_selected_model_and_preserves_alpha(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._create_runtime(root)
            source_path = root / "card.png"
            output_path = root / "card_4x.png"
            Image.new("RGBA", (7, 5), (80, 120, 200, 96)).save(source_path)

            with patch("cardsharp.cpu_runtime.subprocess.Popen", side_effect=FakeProcess) as popen:
                with AIInferenceSession(
                    "realesrgan-x4plus",
                    directory=root,
                ) as session:
                    original_size = upscale_file(
                        source_path,
                        output_path,
                        Engine.AI_GENERAL,
                        ai_session=session,
                    )

            self.assertEqual(original_size, (7, 5))
            self.assertEqual(popen.call_count, 1)
            command = popen.call_args.args[0]
            self.assertEqual(command[-3:], ["realesrgan-x4plus", str(root / "models" / "RealESRGAN_x4plus.pth"), "23"])
            self.assertEqual(popen.call_args.kwargs["shell"], False)
            with Image.open(output_path) as result:
                self.assertEqual(result.size, (28, 20))
                self.assertEqual(result.mode, "RGBA")
                self.assertEqual(result.getpixel((0, 0))[3], 96)

    def test_missing_runtime_reports_installation_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "card.png"
            Image.new("RGB", (4, 3), "white").save(source_path)

            with self.assertRaisesRegex(AIEngineError, "Install CPU AI"):
                upscale_file(source_path, root / "out.png", Engine.AI_ANIME)

    def test_cancelled_cpu_inference_stops_worker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._create_runtime(root)
            cancel_event = threading.Event()

            class BlockingStdin(FakeStdin):
                def write(self, line: str) -> int:
                    request = json.loads(line)
                    if "input" in request:
                        cancel_event.set()
                    return len(line)

            class BlockingProcess(FakeProcess):
                def __init__(self, command: list[str], **kwargs: object) -> None:
                    super().__init__(command, **kwargs)
                    self.stdin = BlockingStdin(self)

            with patch("cardsharp.cpu_runtime.subprocess.Popen", side_effect=BlockingProcess) as popen:
                with self.assertRaises(OperationCancelled):
                    with AIInferenceSession(
                        "realesrgan-x4plus-anime",
                        cancel_event=cancel_event,
                        directory=root,
                    ) as session:
                        session.upscale(Image.new("RGB", (4, 3), "white"))

            self.assertEqual(popen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
