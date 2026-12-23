# Tool environments

[Setup](README.md) · [Commands](../reference/commands.md)

## VoiceStudio Python

- The scripts are in `scripts/`. Run them from the repo root with VoiceStudio's
  Python (on Windows: `vendor\VoiceStudio\.venv\Scripts\python.exe scripts/fit.py <part>`;
  on Linux: `vendor/VoiceStudio/.venv/bin/python scripts/fit.py <part>`;
  on macOS: `vendor/VoiceStudio/.venv/bin/python scripts/fit.py <part>`).
  With `VOICESTUDIO_DIR` set, use that checkout's virtualenv instead.
  A script named alone in these docs (`fit.py`) is one of them.
  Make sure `OMNIVOICE_DATA_DIR` / `OMNIVOICE_CACHE_DIR` are set in the shell if using
  custom paths (on macOS, standard defaults in `~/Library/Application Support/OmniVoice`
  and `~/Library/Caches/OmniVoice` are used automatically when unset; on Linux,
  VoiceStudio's `~/.omnivoice` and Hugging Face's `~/.cache/huggingface/hub`).

## Isolated tools

Several tools run in their own throwaway uv environments, so they can't disturb
VoiceStudio's:
- `separate.py`: audio-separator (on macOS with PyPI torch; on Windows and Linux with CUDA 12.8 PyTorch). Its Roformer model
  (about 900 MB) downloads on first use into the model cache (`audio-separator`).
  On Linux and macOS its `diffq` dependency compiles from source (it has no
  wheel for Python 3.11 there): without a C compiler the environment fails to
  build (on Ubuntu with "error: [Errno 13] Permission denied: 'cc'").
- `second.py`: sherpa-onnx (its models, about 850 MB for Japanese speech,
  1 GB for English, 900 MB for Spanish and 320 MB for Korean, download into the
  model cache on first use).
- `subs.py` and `signs.py`: RapidOCR (its Korean recogniser downloads on first use, for a
  Korean source; uses standard onnxruntime on macOS, onnxruntime-gpu on NVIDIA and CPU inference on AMD).
- `vc.py`: Chatterbox, which `scripts/dub.py generate` starts itself for the
  `"american"` voice.
- `scripts/dubbing/languages/kana.py`: pykakasi, which `lineqa.py` starts itself to read takes in
  Japanese as kana (dubs into Japanese).

To reuse an already tested
audio-separator environment, set `DUB_SEPARATOR_PYTHON` to its Python executable
before starting `run` or `dub.py prep`. The default remains a separate uv
environment. Record a custom interpreter in the machine or job notes.

## Run a tool by hand

- Tools in their own environments (`scripts/dub_anything.py run` starts them itself):
  - `separate.py`:
    macOS: `uv run --no-project --python 3.11 --with torch --with audio-separator --with onnxruntime python scripts/separate.py <clip> ...`
    Windows and Linux: `uv run --no-project --python 3.11 --index https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match --with torch==2.8.0 --with audio-separator --with onnxruntime python scripts/separate.py <clip> ...`
    Windows with an AMD GPU: the same with VoiceStudio's ROCm torch in place of the
    CUDA index and torch (`scripts/gpu.py` prints the arguments; `dub_anything.py` uses them itself)
  - `second.py`: `uv run --no-project --python 3.12 --with sherpa-onnx --with soundfile --with scipy --with pykakasi --with huggingface_hub python scripts/second.py <clip> ...`
  - `subs.py` (burned-in captions):
    macOS: `uv run --no-project --python 3.12 --with rapidocr --with onnxruntime python scripts/subs.py <clip>`
    Windows and Linux: `uv run --no-project --python 3.12 --with rapidocr --with "onnxruntime-gpu[cuda,cudnn]==1.23.2" python scripts/subs.py <clip>`
    (with an AMD GPU, `--with onnxruntime`: the OCR runs on the CPU);
    `signs.py` (text in the picture to translate) runs the same way
  - `pitch.py`, `contour.py`: `uv run --no-project --python 3.12 --with librosa --with soundfile python scripts/<script>`
  - `vc.py` (the `"american"` voice), which `scripts/dub.py generate` starts
    itself: it needs uv on PATH and a Chatterbox clone in `vendor/chatterbox`
    (see [models](models.md)).
