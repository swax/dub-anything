# Windows setup

[Setup overview](README.md) · [Models](models.md) · [Troubleshooting](../directing/troubleshooting.md)

## 1. Tools

### Windows (NVIDIA)
- An NVIDIA GPU with ≥ 6 GB of VRAM. `nvidia-smi` should work.
- NVIDIA driver ≥ 610 if you want `scripts/media.py split --encoder h264_nvenc` (current
  FFmpeg builds need NVENC API 13.1). Otherwise use the default x264.
- `winget install Git.Git astral-sh.uv Gyan.FFmpeg`, then open a new terminal.
- In the clone, `git config core.hooksPath .githooks` turns on the pre-commit
  check (ruff format and lint) and `git config blame.ignoreRevsFile
  .git-blame-ignore-revs` keeps formatting commits out of `git blame`.

### Windows (AMD Radeon)
- A Radeon that AMD's PyTorch wheels for Windows support (RDNA 3, 3.5 and 4,
  the Ryzen AI 300 and Max iGPUs included) and a current Adrenalin driver. Run
  as for NVIDIA, with PyTorch swapped for AMD's ROCm build after `uv sync`
  (step 3). Integrated GPUs share system memory: 32 GB of RAM or more.
- Tools as for NVIDIA (`winget install Git.Git astral-sh.uv Gyan.FFmpeg`).
  `media.py split` encodes with x264. VoiceStudio can transcribe on supported Radeons
  with PyTorch Whisper and its own Whisper checkpoint. The standalone directing
  tools use faster-whisper and a CTranslate2 checkpoint. In the tested Windows
  environment CTranslate2 4.4.0 reports zero GPU devices and uses the CPU, even
  when ROCm PyTorch sees the Radeon. Newer CTranslate2 releases list separate
  [ROCm builds and supported GPUs](https://opennmt.net/CTranslate2/hardware_support.html).

## 2. Data and model directories

Put VoiceStudio's data, its model cache and uv's Python installs somewhere
neutral. The VoiceStudio GUI can share them, and they survive sandboxed shells.
Some sandboxed agent apps (the Claude desktop app, for one) redirect AppData
writes, which breaks `uv sync` ("Missing expected target directory for Python
minor version link").
In PowerShell, then open a new terminal:

```powershell
$d = "C:\VoiceStudioData"
[Environment]::SetEnvironmentVariable("OMNIVOICE_DATA_DIR", "$d\data", "User")
[Environment]::SetEnvironmentVariable("OMNIVOICE_CACHE_DIR", "$d\models", "User")
[Environment]::SetEnvironmentVariable("UV_PYTHON_INSTALL_DIR", "$d\uv\python", "User")
[Environment]::SetEnvironmentVariable("UV_CACHE_DIR", "$d\uv\cache", "User")
[Environment]::SetEnvironmentVariable("HF_TOKEN_PATH", "$env:USERPROFILE\.cache\huggingface\token", "User")
```

## 3. Install VoiceStudio

Follow the [shared installation steps](README.md#3-voicestudio-pinned-fork).

### AMD Radeon ROCm PyTorch

`uv sync` installs the CUDA build, which runs on the CPU here. Swap in AMD's
ROCm build for your GPU's architecture (`gfx1150` for a Radeon 890M or 880M,
`gfx1151` for Ryzen AI Max, `gfx1100`/`gfx1101`/`gfx1102` for an RX 7900/7800/7600,
`gfx1200`/`gfx1201` for an RX 9060/9070):

```powershell
$py = ".\vendor\VoiceStudio\.venv\Scripts\python.exe"; $gfx = "gfx1150"
uv pip install --python $py --index-url https://repo.amd.com/rocm/whl-multi-arch/ --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match "torch[device-$gfx]==2.9.1+rocm7.13.0" "torchvision[device-$gfx]==0.24.0+rocm7.13.0"
uv pip install --python $py --no-deps --reinstall-package torchaudio "torchaudio==2.8.0" --index-url https://pypi.org/simple
$lib = ".\vendor\VoiceStudio\.venv\Lib\site-packages\torchaudio\lib"
foreach ($f in "_torchaudio.pyd", "libtorchaudio.pyd") { Rename-Item "$lib\$f" "$f.disabled-for-rocm" }
& $py -c "import torch, torchaudio, pyannote.audio; print(torch.version.hip, torch.cuda.get_device_name(0))"
```

Torch 2.9.1 is the oldest ROCm build for Windows. Its torchaudio (2.9) no
longer has `torchaudio.info` and `list_audio_backends`, which pyannote 3.x
needs, so torchaudio stays at 2.8. Its compiled extension doesn't load against
torch 2.9, and without it torchaudio is plain Python (soundfile I/O,
resampling, filterbanks), all VoiceStudio and the scripts use. `uv sync` puts
the CUDA build back; the backend runs with `uv run --no-sync`.

`scripts/backend.py gpu` reads the build from the venv: the environment for `audio.py separate`
installs the same one, and every process gets three settings ROCm on Windows
needs (the fork sets the first two in the backend). AOTriton attention
(`TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL=1`): PyTorch calls it experimental
on consumer Radeons and otherwise uses its math attention, which made
OmniVoice twice as slow on a Radeon 890M. PyTorch's own convolutions instead
of MIOpen's: MIOpen searches and compiles kernels for each new input shape, so
the first OmniVoice take sat over 5 minutes in one convolution, and every take
has a new length. And `KMP_DUPLICATE_LIB_OK=TRUE`: ROCm's torch brings LLVM's
OpenMP runtime, CTranslate2 brings Intel's, and Intel's aborts a script that
uses both ("OMP: Error #15"); CUDA's torch uses Intel's too. A test process that
ran new kernels for the first time sometimes stayed busy at exit for over an
hour; if a step's log is complete but the step doesn't end, end that process.

## 4. Start the backend

From this repo, with VoiceStudio's Python:

```powershell
& .\vendor\VoiceStudio\.venv\Scripts\python.exe scripts\backend.py start
```

Check the [health response and logs](README.md#4-start-the-backend).
To run the server in an open terminal instead, use the following command.

```powershell
cd .\vendor\VoiceStudio; uv run --no-sync uvicorn main:app --app-dir backend --host 127.0.0.1 --port 3900
```

## 5. Models

Follow the [model instructions](models.md) for your operating system.

### Optional IndexTTS on AMD

With an AMD GPU, IndexTTS's own venv gets the CUDA build too. Swap it the same
way (it has no torchvision), then `scripts/backend.py restart`:

```powershell
$py = "C:\VoiceStudioData\data\engines\indextts2\index-tts-2.5\.venv\Scripts\python.exe"   # under OMNIVOICE_DATA_DIR
uv pip install --python $py --index-url https://repo.amd.com/rocm/whl-multi-arch/ --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match "torch[device-$gfx]==2.9.1+rocm7.13.0"
uv pip install --python $py --no-deps --reinstall-package torchaudio "torchaudio==2.8.0" --index-url https://pypi.org/simple
$lib = "$(Split-Path (Split-Path $py))\Lib\site-packages\torchaudio\lib"
foreach ($f in "_torchaudio.pyd", "libtorchaudio.pyd") { Rename-Item "$lib\$f" "$f.disabled-for-rocm" }
```

The backend log should then say `IndexTTS venv resolved from
OMNIVOICE_INDEXTTS_DIR`. When its import probe of that venv fails, the backend
quietly builds a CUDA venv of its own in `backend\engines\indextts\.venv`,
which runs on the CPU (IndexTTS logs "CPU mode", about a minute a line). The
fork makes the probe and the sidecar fit this torch, which has no distributed
backend: transformers 4.52 imports `torch.distributed.tensor` unguarded, and
audiotools names `dist.ReduceOp` as a default argument. It also turns
TorchScript's fuser off, whose bf16 kernels corrupt the heap (the process ends
with 0xC0000374), and runs IndexTTS's s2mel diffusion in bf16 instead of
upstream's fp32. On a Radeon 890M that is about 10 s a line against 44 s, with
an output 0.3% different; `OMNIVOICE_INDEXTTS_FP16=0` keeps fp32 throughout.
`audio.py convert` (the `"american"` voice) installs AMD's torchaudio 2.9 for its torch.
Chatterbox only resamples and takes filterbanks with it. `audio.py convert` runs
Chatterbox's flow-matching decoder (its ten steps take nearly all of a take's
time) under bf16 autocast, and the vocoder in fp32. On a Radeon 890M that is
2.7 s a take against 7.2 s, and the converted take moves about 6% as far from
the fp32 one as a fresh seed does (log-mel distance), with the same speaker
similarity, pitch and transcriptions. `DUB_ANYTHING_VC_FP32=1` keeps fp32.

## 6. Check

```powershell
cd <path-to-dub-anything>
$py = ".\vendor\VoiceStudio\.venv\Scripts\python.exe"
& $py scripts\dub.py prep <some short clip>.mp4      # prints a Japanese transcript
```

Continue to [directing](../directing/README.md).
