"""CPU-only Real-ESRGAN runtime and worker lifecycle."""

from __future__ import annotations

import hashlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps


SCALE_FACTOR = 4
TORCH_VERSION = "2.15.0"
NUMPY_VERSION = "2.5.5"
PILLOW_VERSION = "12.3.0"
INSTALLER_PACKAGES = (
    f"torch=={TORCH_VERSION}",
    f"numpy=={NUMPY_VERSION}",
    f"Pillow=={PILLOW_VERSION}",
)
WEIGHTS = {
    "realesrgan-x4plus": (
        "RealESRGAN_x4plus.pth",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        67_040_989,
        "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1",
        23,
    ),
    "realesrgan-x4plus-anime": (
        "RealESRGAN_x4plus_anime_6B.pth",
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
        17_938_799,
        "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da",
        6,
    ),
}
TOTAL_WEIGHT_BYTES = sum(item[2] for item in WEIGHTS.values())
MAX_WEIGHT_DOWNLOAD = 100 * 1024 * 1024
PROGRESS_CALLBACK = Callable[[int], None]


class OperationCancelled(Exception):
    pass


class AIEngineError(RuntimeError):
    pass


class AIInstallError(RuntimeError):
    pass


def runtime_directory() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return root / "CardSharp" / "ai" / f"torch-cpu-{TORCH_VERSION}"


def runtime_python(directory: Path | None = None) -> Path:
    root = directory or runtime_directory()
    return root / "venv" / "Scripts" / "python.exe"


def is_runtime_installed(directory: Path | None = None) -> bool:
    root = directory or runtime_directory()
    return (
        (root / "runtime.ready").is_file()
        and runtime_python(root).is_file()
        and all((root / "models" / spec[0]).is_file() for spec in WEIGHTS.values())
    )


def install_runtime(
    progress: PROGRESS_CALLBACK | None = None,
    cancel_event: threading.Event | None = None,
    directory: Path | None = None,
    base_python: str | None = None,
) -> Path:
    """Create an isolated CPU PyTorch environment and fetch verified model weights."""
    if sys.version_info < (3, 11) or sys.version_info >= (3, 16):
        raise AIInstallError(
            "The CPU AI engine requires Python 3.11–3.15. "
            "Run CardSharp with a supported Python version and try again."
        )
    target = directory or runtime_directory()
    if is_runtime_installed(target):
        return target

    try:
        target.mkdir(parents=True, exist_ok=True)
        if progress:
            progress(3)
        _run_setup_command(
            [
                base_python or sys.executable,
                "-m", "venv",
                str(target / "venv"),
            ],
            target,
            "Could not create the isolated CPU AI environment",
            progress=lambda value: progress(value) if progress else None,
            progress_start=3,
            progress_end=8,
            cancel_event=cancel_event,
        )
        if progress:
            progress(8)
        _run_setup_command(
            [
                str(runtime_python(target)),
                "-m", "pip",
                "install",
                "--disable-pip-version-check",
                "--no-cache-dir",
                "--only-binary=:all:",
                *INSTALLER_PACKAGES,
            ],
            target,
            "Could not install the CPU AI libraries",
            progress=lambda value: progress(value) if progress else None,
            progress_start=8,
            progress_end=72,
            cancel_event=cancel_event,
        )
    except OperationCancelled:
        raise
    except AIInstallError:
        raise
    except OSError as error:
        raise AIInstallError(f"Could not prepare the CPU AI environment: {error}") from error

    model_dir = target / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    for model_name, (filename, url, expected_size, expected_hash, _blocks) in WEIGHTS.items():
        if cancel_event and cancel_event.is_set():
            raise OperationCancelled()
        path = model_dir / filename
        if path.is_file() and _matches_file(path, expected_size, expected_hash):
            downloaded += expected_size
            continue
        try:
            _download_weight(
                url,
                path,
                expected_size,
                expected_hash,
                cancel_event,
                lambda count: progress(72 + min(26, (downloaded + count) * 26 // TOTAL_WEIGHT_BYTES))
                if progress else None,
            )
        except OperationCancelled:
            raise
        except (AIInstallError, OSError) as error:
            raise AIInstallError(f"Could not install the {model_name} AI model: {error}") from error
        downloaded += expected_size

    if cancel_event and cancel_event.is_set():
        raise OperationCancelled()
    marker = target / "runtime.ready"
    marker.write_text(f"torch={TORCH_VERSION}\nbackend=cpu\n", encoding="ascii")
    if progress:
        progress(100)
    return target


def _run_setup_command(
    command: list[str],
    working_directory: Path,
    error_prefix: str,
    progress: Callable[[int], None],
    progress_start: int,
    progress_end: int,
    cancel_event: threading.Event | None,
) -> None:
    log_path = working_directory / "install.log"
    with log_path.open("w", encoding="utf-8", errors="replace") as log_file:
        try:
            process = subprocess.Popen(
                command,
                cwd=working_directory,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                shell=False,
            )
        except OSError as error:
            raise AIInstallError(f"{error_prefix}: {error}") from error

        current_progress = progress_start
        while process.poll() is None:
            if cancel_event and cancel_event.is_set():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise OperationCancelled()
            if current_progress < progress_end:
                current_progress += 1
                progress(current_progress)
            time.sleep(0.5)

    if process.returncode:
        details = log_path.read_text(encoding="utf-8", errors="replace")[-4000:].strip()
        raise AIInstallError(f"{error_prefix}. {details}")


def _matches_file(path: Path, expected_size: int, expected_hash: str) -> bool:
    if path.stat().st_size != expected_size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected_hash


def _download_weight(
    url: str,
    output_path: Path,
    expected_size: int,
    expected_hash: str,
    cancel_event: threading.Event | None,
    progress: Callable[[int], None] | None = None,
) -> None:
    digest = hashlib.sha256()
    downloaded = 0
    temporary_path = output_path.with_suffix(output_path.suffix + ".part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "CardSharp/1.0", "Accept": "application/octet-stream"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            with temporary_path.open("wb") as file:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise OperationCancelled()
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_WEIGHT_DOWNLOAD or downloaded > expected_size:
                        raise AIInstallError("The model download exceeded its expected size.")
                    file.write(chunk)
                    digest.update(chunk)
                    if progress:
                        progress(downloaded)
    except OperationCancelled:
        temporary_path.unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as error:
        temporary_path.unlink(missing_ok=True)
        raise AIInstallError(f"Could not download the official model weights: {error}") from error

    if downloaded != expected_size or digest.hexdigest() != expected_hash:
        temporary_path.unlink(missing_ok=True)
        raise AIInstallError("The downloaded model failed its size or SHA-256 verification.")
    temporary_path.replace(output_path)


class AIInferenceSession:
    """Keep one CPU model worker alive to avoid reloading weights for each batch image."""

    def __init__(
        self,
        model_name: str,
        cancel_event: threading.Event | None = None,
        directory: Path | None = None,
    ) -> None:
        if model_name not in WEIGHTS:
            raise AIEngineError(f"Unsupported Real-ESRGAN CPU model: {model_name}")
        self.root = directory or runtime_directory()
        if not is_runtime_installed(self.root):
            raise AIEngineError(
                "The CPU AI runtime and models are not installed. Use “Install CPU AI” in settings."
            )

        self.cancel_event = cancel_event
        self._responses: queue.Queue[str | None] = queue.Queue()
        self._temporary_directory = tempfile.TemporaryDirectory(prefix="cardsharp-cpu-")
        temp_dir = Path(self._temporary_directory.name)
        self.input_path = temp_dir / "input.png"
        self.output_path = temp_dir / "output.png"
        self._log_path = temp_dir / "worker.log"
        self._log_file = self._log_path.open("w", encoding="utf-8", errors="replace")
        spec = WEIGHTS[model_name]
        worker_path = Path(__file__).with_name("cpu_inference_worker.py")
        command = [
            str(runtime_python(self.root)),
            str(worker_path),
            model_name,
            str(self.root / "models" / spec[0]),
            str(spec[4]),
        ]
        try:
            self.process = subprocess.Popen(
                command,
                cwd=self.root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log_file,
                text=True,
                encoding="utf-8",
                bufsize=1,
                shell=False,
            )
        except OSError as error:
            self._cleanup()
            raise AIEngineError(f"Could not start the CPU AI worker: {error}") from error

        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        try:
            ready = self._next_response(timeout=300)
        except (AIEngineError, OperationCancelled):
            self._stop(force=True)
            raise
        if not ready.get("ready"):
            self._stop(force=True)
            raise AIEngineError(f"Could not load the CPU AI model: {ready.get('error', 'unknown error')}")

    def _read_stdout(self) -> None:
        if self.process.stdout is None:
            self._responses.put(None)
            return
        for line in self.process.stdout:
            self._responses.put(line)
        self._responses.put(None)

    def _next_response(self, timeout: int) -> dict[str, object]:
        deadline = time.monotonic() + timeout
        while True:
            if self.cancel_event and self.cancel_event.is_set():
                self._stop(force=True)
                raise OperationCancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._stop(force=True)
                raise AIEngineError("CPU AI inference timed out.")
            try:
                line = self._responses.get(timeout=min(0.1, remaining))
            except queue.Empty:
                if self.process.poll() is not None:
                    raise AIEngineError(self._read_worker_error())
                continue
            if line is None:
                raise AIEngineError(self._read_worker_error())
            try:
                response = json.loads(line)
            except json.JSONDecodeError as error:
                raise AIEngineError("The CPU AI worker returned an invalid response.") from error
            if not isinstance(response, dict):
                raise AIEngineError("The CPU AI worker returned an invalid response.")
            return response

    def _read_worker_error(self) -> str:
        self._log_file.flush()
        details = self._log_path.read_text(encoding="utf-8", errors="replace").strip()
        if details:
            return f"CPU AI worker stopped unexpectedly: {details[-2000:]}"
        return "CPU AI worker stopped unexpectedly."

    def upscale(self, source: Image.Image) -> Image.Image:
        oriented = ImageOps.exif_transpose(source)
        original_size = oriented.size
        expected_size = (original_size[0] * SCALE_FACTOR, original_size[1] * SCALE_FACTOR)
        has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
        rgba = oriented.convert("RGBA") if has_alpha else None
        icc_profile = source.info.get("icc_profile")
        rgb = oriented.convert("RGB")
        self.output_path.unlink(missing_ok=True)
        save_options = {"icc_profile": icc_profile} if icc_profile else {}
        rgb.save(self.input_path, format="PNG", **save_options)

        if self.process.stdin is None:
            raise AIEngineError("The CPU AI worker input stream is unavailable.")
        request = json.dumps({"input": str(self.input_path), "output": str(self.output_path)})
        try:
            self.process.stdin.write(request + "\n")
            self.process.stdin.flush()
        except OSError as error:
            raise AIEngineError(f"Could not send an image to the CPU AI worker: {error}") from error

        response = self._next_response(timeout=3600)
        if not response.get("ok"):
            raise AIEngineError(str(response.get("error", "CPU AI inference failed.")))
        if not self.output_path.is_file():
            raise AIEngineError("The CPU AI worker finished without creating an output image.")
        try:
            with Image.open(self.output_path) as output:
                output.load()
                result = output.convert("RGB")
        except OSError as error:
            raise AIEngineError(f"The CPU AI worker returned an unreadable image: {error}") from error
        if result.size != expected_size:
            raise AIEngineError(
                f"The CPU AI worker returned {result.width} × {result.height}; "
                f"expected {expected_size[0]} × {expected_size[1]}."
            )
        if rgba is not None:
            result.putalpha(
                rgba.getchannel("A").resize(expected_size, Image.Resampling.LANCZOS)
            )
        if icc_profile:
            result.info["icc_profile"] = icc_profile
        return result

    def close(self) -> None:
        self._stop(force=False)

    def _stop(self, force: bool) -> None:
        process = getattr(self, "process", None)
        if process is not None and process.poll() is None:
            if not force and process.stdin is not None:
                try:
                    process.stdin.write('{"command":"stop"}\n')
                    process.stdin.flush()
                except OSError:
                    force = True
            if force:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self._cleanup()

    def _cleanup(self) -> None:
        log_file = getattr(self, "_log_file", None)
        if log_file and not log_file.closed:
            log_file.close()
        temporary_directory = getattr(self, "_temporary_directory", None)
        if temporary_directory is not None:
            temporary_directory.cleanup()

    def __enter__(self) -> AIInferenceSession:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()
