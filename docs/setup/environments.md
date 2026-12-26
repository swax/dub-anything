# Tool environments

[Setup](README.md) · [Commands](../reference/commands.md)

## VoiceStudio Python

- The scripts are in `scripts/`. Run them from the repo root with VoiceStudio's
  Python (on Windows: `vendor\VoiceStudio\.venv\Scripts\python.exe scripts/qa.py fit <part>`;
  on Linux: `vendor/VoiceStudio/.venv/bin/python scripts/qa.py fit <part>`;
  on macOS: `vendor/VoiceStudio/.venv/bin/python scripts/qa.py fit <part>`).
  With `VOICESTUDIO_DIR` set, use that checkout's virtualenv instead.
  Short forms such as `qa.py fit` mean `scripts/qa.py fit` with that interpreter.
  Make sure `OMNIVOICE_DATA_DIR` / `OMNIVOICE_CACHE_DIR` are set in the shell if using
  custom paths (on macOS, standard defaults in `~/Library/Application Support/OmniVoice`
  and `~/Library/Caches/OmniVoice` are used automatically when unset; on Linux,
  VoiceStudio's `~/.omnivoice` and Hugging Face's `~/.cache/huggingface/hub`).

## Isolated tools

Several tools run in their own throwaway uv environments, so they can't disturb
VoiceStudio's:
- `audio.py separate`: audio-separator (on macOS with PyPI torch; on Windows and Linux with CUDA 12.8 PyTorch). Its Roformer model
  (about 900 MB) downloads on first use into the model cache (`audio-separator`).
  On Linux and macOS its `diffq` dependency compiles from source (it has no
  wheel for Python 3.11 there): without a C compiler the environment fails to
  build (on Ubuntu with "error: [Errno 13] Permission denied: 'cc'").
- `audio.py second`: sherpa-onnx (its models, about 850 MB for Japanese speech,
  1 GB for English, 900 MB for Spanish or French and 320 MB for Korean, download into the
  model cache on first use).
- `media.py subs` and `media.py signs`: RapidOCR (its Korean recogniser downloads on first use, for a
  Korean source). The captions are read with onnxruntime-gpu on NVIDIA and on the CPU elsewhere, the
  signs on the CPU everywhere, beside the renders.
- `audio.py convert`: Chatterbox, which `scripts/dub.py generate` starts itself for the
  `"american"` voice.
- `scripts/dubbing/languages/kana.py`: pykakasi, which `qa.py lines` starts itself to read takes in
  Japanese as kana (dubs into Japanese).

To reuse an already tested
audio-separator environment, set `DUB_SEPARATOR_PYTHON` to its Python executable
before starting `run` or `dub.py prep`. The default remains a separate uv
environment. Record a custom interpreter in the machine or job notes.

## Run a tool by hand

- Tools in their own environments (`scripts/dub_anything.py run` starts them itself):
  - `audio.py separate`:
    macOS: `uv run --no-project --python 3.11 --with torch --with audio-separator --with onnxruntime python scripts/audio.py separate <clip> ...`
    Windows and Linux: `uv run --no-project --python 3.11 --index https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match --with torch==2.8.0 --with audio-separator --with onnxruntime python scripts/audio.py separate <clip> ...`
    Windows with an AMD GPU: the same with VoiceStudio's ROCm torch in place of the
    CUDA index and torch (`scripts/backend.py gpu` prints the arguments; `dub_anything.py` uses them itself)
  - `audio.py second`: `uv run --no-project --python 3.12 --with sherpa-onnx --with soundfile --with scipy --with pykakasi --with huggingface_hub python scripts/audio.py second <clip> ...`
  - `media.py subs` (burned-in captions):
    macOS: `uv run --no-project --python 3.12 --with rapidocr --with onnxruntime python scripts/media.py subs <clip>`
    Windows and Linux: `uv run --no-project --python 3.12 --with rapidocr --with "onnxruntime-gpu[cuda,cudnn]==1.23.2" python scripts/media.py subs <clip>`
    (with an AMD GPU, `--with onnxruntime`: the OCR runs on the CPU)
  - `media.py signs` (text in the picture to translate) on any machine:
    `uv run --no-project --python 3.12 --with rapidocr --with onnxruntime python scripts/media.py signs <clip>`
    (a job's slug in place of the clip reads all of its parts that haven't been read yet)
  - For pitch, run `uv run --no-project --python 3.12 --with librosa --with soundfile python scripts/audio.py pitch <part>`.
    For a specific stretch, replace `pitch <part>` with `contour <part> <start> <end>`.
  - `audio.py convert` (the `"american"` voice), which `scripts/dub.py generate` starts
    itself: it needs uv on PATH and a Chatterbox clone in `vendor/chatterbox`
    (see [models](models.md)).
