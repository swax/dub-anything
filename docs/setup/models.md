# Models and access

[Setup, step 5](README.md#5-install-the-models) · [Tool environments](environments.md)

## Core models (about 15 GB)

### macOS and Linux
```bash
api="http://127.0.0.1:3900"
for r in "k2-fsa/OmniVoice" "Systran/faster-whisper-large-v3" "audio-cpp/audio.cpp-gguf"; do
  curl -s -X POST "$api/models/install" -H "Content-Type: application/json" -d "{\"repo_id\":\"$r\"}"
done
curl -s -X POST "$api/engines/audiocpp/runtime/install"
curl -s "$api/models/install/status"
```

### Windows
```powershell
$api = "http://127.0.0.1:3900"
foreach ($r in "k2-fsa/OmniVoice", "Systran/faster-whisper-large-v3", "audio-cpp/audio.cpp-gguf") {
  Invoke-RestMethod -Method Post "$api/models/install" -ContentType application/json -Body (@{repo_id=$r} | ConvertTo-Json) }
Invoke-RestMethod -Method Post "$api/engines/audiocpp/runtime/install"      # Sortformer runtime (optional)
Invoke-RestMethod "$api/models/install/status"                               # progress
```

## Speaker diarization

**pyannote** (speaker diarisation, needed for clips longer than 2 minutes). Accept
the licenses of `pyannote/speaker-diarization-3.1` and
`pyannote/segmentation-3.0` on Hugging Face. Then log in with a read token and
install it:

### macOS and Linux
```bash
hf auth login   # or hf login; on Linux vendor/VoiceStudio/.venv/bin/hf
curl -s -X POST "http://127.0.0.1:3900/models/install" -H "Content-Type: application/json" -d '{"repo_id":"pyannote/speaker-diarization-3.1"}'
curl -s -X POST "http://127.0.0.1:3900/engines/diarisation/select" -H "Content-Type: application/json" -d '{"engine_id":"pyannote"}'
```

### Windows
```powershell
.\vendor\VoiceStudio\.venv\Scripts\hf.exe auth login
Invoke-RestMethod -Method Post "$api/models/install" -ContentType application/json -Body '{"repo_id":"pyannote/speaker-diarization-3.1"}'
Invoke-RestMethod -Method Post "$api/engines/diarisation/select" -ContentType application/json -Body '{"engine_id":"pyannote"}'
```

## Engine selection and model terms

Installing the audio.cpp bundle can switch the active diarisation engine to
Sortformer, so select pyannote again afterwards. Sortformer is limited to 120 s
clips and 4 speakers.

The backend also reapplies its saved performance profile at startup. Set the
ASR and diarisation families to Quality when you need large-v3 and pyannote
to remain selected across restarts. Check the resulting selections before prep.

Some installed models require a local acknowledgment of their model terms
before first use. Present the backend's disclosure and linked terms to the user,
then record acceptance only after their explicit answer. Existing Hugging Face
access and downloaded weights do not replace that acknowledgment.

If the audio.cpp runtime install fails with `PermissionError ... Access is denied`
on the final rename, Defender was scanning the new DLLs. Post the install again.

## Optional American voice

IndexTTS 2.5 is optional (about 12 GB). Install it through the running backend:
`POST http://127.0.0.1:3900/engines/sidecar/indextts2/install`, then poll
`.../install/status`.

On a Windows Radeon, [switch the IndexTTS environment to ROCm](windows.md#optional-indextts-on-amd) before rendering.

**The `"american"` voice** (optional) needs IndexTTS 2.5 (above) and Chatterbox's
voice converter, which `audio.py convert` runs in its own uv environment. Clone its source
into the repo's `vendor` folder (git-ignored):

```powershell
git clone --depth 1 https://github.com/resemble-ai/chatterbox vendor\chatterbox
```

The weights (`ResembleAI/chatterbox`, about 1 GB) download into the Hugging Face
cache (`HF_HUB_CACHE`, else `OMNIVOICE_CACHE_DIR`) on the first conversion.

Finish with the check for [Windows](windows.md#6-check), [macOS](macos.md#6-check) or [Linux](linux.md#6-check).
