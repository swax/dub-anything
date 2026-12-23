# Linux and WSL setup

[Setup overview](README.md) · [Models](models.md) · [Troubleshooting](../directing/troubleshooting.md)

## 1. Tools

- An NVIDIA GPU with ≥ 6 GB of VRAM and its driver. `nvidia-smi` should work.
  Checked on Ubuntu 22.04 under WSL2, where the Windows NVIDIA driver provides
  CUDA and NVENC inside Linux: don't install a Linux NVIDIA driver in WSL.
- `sudo apt install git ffmpeg psmisc build-essential` and uv:
  `curl -LsSf https://astral.sh/uv/install.sh | sh`. psmisc has `fuser`,
  which `scripts/backend.py` uses when `lsof` is missing. The compiler builds
  audio-separator's `diffq` for `audio.py separate` (see [isolated tools](environments.md)). Ubuntu's ffmpeg has
  `h264_nvenc`, which `media.py split` picks when the driver takes it.
- For dubs into Japanese, Korean or Chinese, `sudo apt install fonts-noto-cjk`:
  subtitle styles name Windows fonts, and fontconfig substitutes one that has
  the characters (in signs previews, and in players on this machine).
- In WSL, keep the clones, `videos/` and the data and model folders in the
  Linux filesystem (`~/`), not under `/mnt/c`: reading the Windows drive from
  WSL is many times slower (about 25 MB/s copying models), and a dub reads and
  writes gigabytes of audio.
- In WSL a missing command fails with "Permission denied" rather than "not
  found": WSL appends the Windows PATH, and some of its folders can't be
  searched from Linux. "Permission denied: 'cc'" means there is no compiler.
  The backend log's "torch.compile disabled ... Permission denied: 'nvcc'"
  is harmless: without the CUDA toolkit OmniVoice runs uncompiled, as on Windows.
- In the clone, `git config core.hooksPath .githooks` and
  `git config blame.ignoreRevsFile .git-blame-ignore-revs`, as on the others.

## 2. Data and model directories

By default VoiceStudio keeps its data in `~/.omnivoice` (dub jobs in
`~/.omnivoice/dub_jobs`) and its models in Hugging Face's own cache
(`~/.cache/huggingface/hub`); the scripts' own models, like the one for `audio.py separate`,
go in `~/.cache/OmniVoice`. To put them elsewhere, add to your `~/.bashrc`:
```bash
export OMNIVOICE_DATA_DIR="$HOME/VoiceStudioData/data"
export OMNIVOICE_CACHE_DIR="$HOME/VoiceStudioData/models"
```
In WSL, models already downloaded on the Windows side can be copied over
instead of downloaded again: the `models--*` folders of the Windows cache
(`C:\VoiceStudioData\models` on Windows, `/mnt/c/VoiceStudioData/models` in WSL) go
into the Hugging Face cache as they are, and `audio-separator/` into the
scripts' folder (with `OMNIVOICE_CACHE_DIR` set, both are that folder).

## 3. Install VoiceStudio

Follow the [shared installation steps](README.md#3-voicestudio-pinned-fork).

## 4. Start the backend

```bash
vendor/VoiceStudio/.venv/bin/python scripts/backend.py start
```
It starts detached, in its own session with no terminal input,
and waits for `/health`. With `OMNIVOICE_DATA_DIR` set the log is `backend.log`
beside the data folder, else in the VoiceStudio checkout.

In WSL, run one backend on port 3900 at a time: WSL forwards its ports to
Windows, so a WSL backend answers the Windows scripts too, with Linux paths.
Stop the Windows one before starting it in WSL (and the other way round), or
give one of them another port through `VOICESTUDIO_API`. They share the GPU,
and the GPU lock (`work/gpu.lock`) is per clone, so don't dub on both sides
at once either. A WSL backend outlives the shell that started it, but not the
distribution: WSL may stop that once no WSL terminal or command is left
running. `scripts/dub_anything.py run` keeps one running while it works.

## 5. Models

Follow the [model instructions](models.md) for your operating system.

## 6. Check

```bash
cd <path-to-dub-anything>
vendor/VoiceStudio/.venv/bin/python scripts/dub.py prep <some short clip>.mp4   # prints a Japanese transcript
```

Continue to [directing](../directing/README.md).
