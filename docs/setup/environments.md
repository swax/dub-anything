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

Run every tool with VoiceStudio's Python. `audio.py separate`, `audio.py second`,
`media.py subs` and `media.py signs` start themselves again in their own environment
when that Python lacks a library they need. They need uv on PATH, and uv downloads the
libraries the first time. The commands behind them are in
`scripts/dubbing/jobs/job_tools.py`: on Windows and Linux with CUDA's PyTorch, on Windows with an AMD GPU
with VoiceStudio's ROCm torch (`scripts/backend.py gpu` prints the arguments), on macOS with PyPI's.

`audio.py convert` (the `"american"` voice), which `scripts/dub.py generate` starts
itself, needs uv on PATH and a Chatterbox clone in `vendor/chatterbox`
(see [models](models.md)).
