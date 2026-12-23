# Setup for agents

**If you're a human, start with the [README](../../README.md#getting-started).**
Ask your desktop AI coding app to dub your movie or show; it handles setup for you.

Agents: follow this guide to install and verify any missing prerequisites before
starting the dub. Reuse working installations and handle routine setup issues
yourself. Ask the user when a step needs their sign-in, license acceptance or
permissions you don't have.

Dub Anything needs a running [VoiceStudio fork](https://github.com/swax/VoiceStudio)
backend, its models, and ffmpeg. The fork is pinned as the `vendor/VoiceStudio`
Git submodule; setup initializes it automatically.

## Install in order

Choose [Windows](windows.md), [macOS](macos.md) or [Linux and WSL](linux.md).
Keep that page open for the platform commands in steps 1, 2, 4 and 6.
For a rented GPU use the [cloud guide](../cloud/README.md) instead.

1. Install system tools and check the GPU.
2. Choose data and model directories. Reuse the machine's existing paths.
3. [Initialize the pinned VoiceStudio fork](#3-voicestudio-pinned-fork).
4. Start the backend and check its device.
5. [Install the models](models.md) and confirm access to gated downloads.
6. Run the platform checks. The runner starts the [isolated tools](environments.md)
   as needed.

See [troubleshooting](../directing/troubleshooting.md) for driver, memory,
OCR and backend failures. Run commands from the repository root.

## 2. Data and model directories

Dub Anything's scripts find VoiceStudio's jobs through `OMNIVOICE_DATA_DIR` (or system defaults), so set it in any shell that runs them if you use a custom path.

These locations have different retention rules: data contains job media and
voice profiles, the model cache contains reusable downloads and uv's cache contains
regenerable packages and tool environments, while its Python directory contains
the interpreters those tools need. Follow
[storage cleanup](../directing/package.md#7-storage-cleanup) after each accepted job. Retire
the job media, including timestamped backend exports, before considering model
removal. On Windows, account for hard links rather than adding folder sizes.

## 3. VoiceStudio, pinned fork

From the Dub Anything repository root, with Git, uv and a standard Python 3.11+
installed, run:

### Windows
```powershell
python scripts/setup.py
& .\vendor\VoiceStudio\.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"   # True on NVIDIA
```

### macOS and Linux
```bash
python3 scripts/setup.py
vendor/VoiceStudio/.venv/bin/python -c "import torch; print(torch.cuda.is_available())"   # True on NVIDIA
```

Setup runs `git submodule update --init` for `vendor/VoiceStudio`,
then `uv sync --locked` and VoiceStudio's own prerequisite setup in that checkout.
It checks out the exact commit recorded by Dub Anything. A normal Git clone
includes everything setup needs. VoiceStudio's nested community gallery is
optional for dubbing. Recursively cloning it can prompt for separate GitHub
access. GitHub's source ZIP omits the submodule and Git metadata. Setup installs
the Python dependencies. See [step 5](models.md) for the model weights.

For source initialization alone, run `python scripts/setup.py --init-only`
(`python3` on macOS/Linux). This also updates an existing submodule to the pin
after pulling Dub Anything. It does not use `--remote` or force local changes.
Use this option when keeping a customized GPU environment: a full setup's
`uv sync` restores the default torch packages.

The backend checks `VOICESTUDIO_DIR` first, then the bundled fork, then a macOS
desktop runtime, then a sibling `VoiceStudio` checkout. Existing installations
still work as fallbacks. To deliberately keep using one after initializing the
submodule, set `VOICESTUDIO_DIR` to its path; full setup also installs dependencies
there. The bundled fork is the default and includes the changes this pipeline
needs; an unmodified desktop release may lack them. Data and model directories
stay in the locations from section 2, so they can be shared with an existing
installation.

On Windows with AMD hardware, follow the [ROCm steps](windows.md#amd-radeon-rocm-pytorch)
after installing the fork and before starting the backend.

On macOS, PyTorch on Apple Silicon uses Metal / MPS acceleration. On Windows and
Linux, `uv sync` installs CUDA 12.8 PyTorch. VoiceStudio's `scripts/setup.py` adds
the cuDNN 8 libraries that faster-whisper needs next to PyTorch's cuDNN 9. The
scripts load them before Whisper runs (`core.whisper_setup`); on Linux without
them, Whisper on the GPU fails with "Could not load library libcudnn_ops_infer.so.8".

The pinned backend honors source-language hints during dubbing transcription.
The fork adds per-line voice references (`scripts/dub.py generate --line-ref`),
emotion references for engines that support them, and per-segment seed overrides.
These controls also participate in take fingerprints. It reports measured lengths on overflow, supports
telephone filtering and preserves the reverb tails of `echo` and `pa`.
The [fork README](https://github.com/swax/VoiceStudio#voicestudio-for-dub-anything)
summarizes the changes. CPU float32 selection, IndexTTS duration/speed
control, the upload that waits for a client's separated stems (`external_stems`,
with the route that attaches them) and forking a prepared job for a second voice
over the same media (`scripts/dub.py fork`) are now supplied by upstream.

The integration retains upstream's atomic take publication. A successful
render publishes reusable takes; failed or cancelled attempts cannot replace
them. The old patch's reuse of newly made takes after a failed first render
was retired, so resolve predicted overflows before rendering. Windows AMD
adjustments apply only to the verified legacy `2.9.1+rocm7.13.x` Torch build;
other builds retain upstream's dispatch and precision policy. See
[the machine gotchas](../directing/troubleshooting.md).

## 4. Start the backend

Use the start command on your platform page.

It starts the backend detached (it keeps running after the terminal or the
agent's session closes), logs to `backend.log` beside the data folder, and
waits until `http://127.0.0.1:3900/health` returns
`{"status":"ok","device":"cuda (...)"}` (or `"device":"mps"` on Apple Silicon). `scripts/backend.py status`, `stop` and
`restart` do what they say; `scripts/dub_anything.py run` starts it when it's down.

Restart it after an NVIDIA driver update. A backend that was running across the
update reports "CUDA out of memory" on an empty GPU and falls back to the CPU,
while `/health` still says `cuda`.

### Shared backend and GPU lock

- Restart after a system update or when renders crawl.
  Every job on the machine shares the backend. `stop`, `restart` and `unload` wait for
  the GPU lock, so a render in progress (yours or another job's) finishes its
  step first. `--now` skips the wait, for a backend wedged under a tool that
  still holds the lock.

- One GPU job at a time is enforced: every GPU tool waits for the GPU lock
  (`gpulock.py`) before it loads a model, and prints who holds it. So you can run
  `audio.py words` or `qa.py fit` while `scripts/dub_anything.py run` renders; they queue.
  Several jobs can run at once the same way: their steps take turns on the GPU,
  so two dubs finish no sooner than one after the other. A job has one `run` at
  a time: a second one on the same job is refused and names the first.

## 5. Install the models

Follow [Models](models.md) for speech recognition, diarization and voice synthesis.
Only set up the optional voice conversion stack when the job calls for it.

## 6. Check the installation

Run the check on your platform page in the shell that will run the dub.
Confirm the GPU backend and paths. See [isolated tools](environments.md)
for the first-use downloads and manual invocations.

Voice profiles are rebuilt automatically from each job's `voices.json` on first use.
Profile ids are machine-specific and cached in the job's `profiles.json`.

## Playback in QuickTime

Original audio keeps its language tags by default. If QuickTime selects an
English original instead of the default dub, add `--quicktime-audio` when
creating the job with `scripts/dub_anything.py new`. This optional workaround
tags retained English original audio as `und` while preserving other languages.
For manual assembly and delivery, pass `--quicktime-audio` to both
`scripts/media.py assemble` and `scripts/media.py deliver`.
