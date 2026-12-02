set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

python := env_var_or_default("PYTHON", "py -3.15")

default:
    @just --list

init:
    {{python}} -m pip install -r requirements.txt

run: init
    {{python}} -m cardsharp

test: init
    {{python}} -m unittest discover -s tests -v

check: init
    {{python}} -m compileall -q app.py cardsharp tests

build: init
    {{python}} -m pip install -r requirements-build.txt
    {{python}} -m PyInstaller --noconfirm --clean --windowed --name CardSharp --add-data "cardsharp/cpu_inference_worker.py;cardsharp" app.py
