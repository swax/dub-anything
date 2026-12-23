# macOS setup

[Setup overview](README.md) · [Models](models.md) · [Troubleshooting](../directing/troubleshooting.md)

## 1. Tools

- macOS 13.3+ (Ventura or newer). On Apple Silicon (M1/M2/M3/M4), Metal (MPS) acceleration is used automatically.
- Install tools via Homebrew:
  ```bash
  brew install git uv ffmpeg
  ```
  *(Note: Standard Homebrew `ffmpeg` is sufficient. Dub Anything includes automatic PIL fallbacks for casting previews when FFmpeg is built without `drawtext`.)*
- In the clone, turn on pre-commit hooks and git blame filters:
  ```bash
  git config core.hooksPath .githooks
  git config blame.ignoreRevsFile .git-blame-ignore-revs
  ```

## 2. Data and model directories

By default, Dub Anything and VoiceStudio place data in:
- Data / dub jobs: `~/Library/Application Support/OmniVoice/dub_jobs`
- Model caches: `~/Library/Caches/OmniVoice/hf_cache`

To customize these or keep them on a specific drive, add to your `~/.zshrc`:
```bash
export OMNIVOICE_DATA_DIR="$HOME/VoiceStudioData/data"
export OMNIVOICE_CACHE_DIR="$HOME/VoiceStudioData/models"
```

## 3. Install VoiceStudio

Follow the [shared installation steps](README.md#3-voicestudio-pinned-fork).

## 4. Start the backend

From this repo:
```bash
python3 scripts/backend.py start
```
Or directly from VoiceStudio:
```bash
cd vendor/VoiceStudio && uv run --no-sync uvicorn main:app --app-dir backend --host 127.0.0.1 --port 3900
```

## 5. Models

Follow the [model instructions](models.md) for your operating system.

## 6. Check

```bash
vendor/VoiceStudio/.venv/bin/python scripts/dub.py prep <some short clip>.mp4      # prints a Japanese transcript
```

Continue to [directing](../directing/README.md).
