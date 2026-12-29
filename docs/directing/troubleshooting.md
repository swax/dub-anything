# Troubleshooting

Part of [directing a dub](README.md): read its file formats and workflow overview first.

The backend's and the hardware's traps: stems, GPU memory, drivers, OCR pools, AMD and
Apple GPUs. Directing's own are in [gotchas.md](gotchas.md).

## Shared stems

- **VoiceStudio reuses separated stems by video content, but not for prep.**
  An upload it separates copies the stems of the newest job made from the
  same video, including stems `audio.py separate` swapped in. `dub.py prep` uploads
  without separation, which neither reuses nor offers stems: every part is
  separated by `audio.py separate`, recorded in `separator.json`. An A/B copy of a
  part is a fork (`dub.py fork`), which shares the part's stems by hard link.

## Memory and slow renders

- **A long-running backend can fill the GPU.** After many renders (other engines
  included), PyTorch's cache can hold almost all the VRAM while only OmniVoice
  is loaded (`GET /model/loaded` shows the free memory). Renders then slow to
  tens of seconds a line, and long per-line references fail with "Generation
  failed". `POST /system/flush-memory` on the backend releases it without
  unloading anything; `scripts/dub.py generate` calls it before and after each run.
  Prepping fills it too: transcription and diarisation stay loaded, and the
  first render then failed with "out of memory", even in the flush itself.
  Unloading them (`POST /system/flush-memory?unload_model=true`,
  `backend.unload()`) hands most of it back: about 0.8 GB stays reserved,
  steady across several preps. `dub_anything.py` unloads before the first
  render after a prep and restarts the backend only if more than a gigabyte
  stays reserved, and it restarts it when a render runs out of memory. The
  prep-to-render flag is local to the runner process: restarting the runner
  after prep loses it. In that case, finish current GPU work and unload the
  backend's models (or restart it) before the first render; prepared parts
  and existing takes are reused. With both voices, the backend keeps the
  American voice's engine loaded after its render, and the next part's actor
  render ran out of memory on a long per-line reference about one part in six;
  the restart cleared it each time. A program outside the dub using the GPU
  (another project's job) makes the retry fail too: two failures block the
  part, and the next `scripts/dub_anything.py run` retries it.
  Long references can also fill VRAM within a single native synthesis batch.
  If those batches crawl, try `OMNIVOICE_DUB_BATCH_WIDTH=2` in the backend's
  startup environment to generate fewer lines together. Wait for your current
  tools to finish before restarting the backend, and carry the setting in the
  job runner's environment so automatic restarts keep it.
  The GPU lock schedules active tools, but idle backend models still occupy
  VRAM. After prep, if standalone transcription or window checks slow down,
  finish backend tasks and unload its idle models or restart it before those
  checks. Run broad test suites with GPU access disabled while a dub is active.
  In PowerShell, use `$env:CUDA_VISIBLE_DEVICES='-1'`; assigning an empty string
  can remove the variable and leave the GPU available.

## Cold starts

- **Time cold starts separately from warm synthesis.** On Linux, if the first
  couple of lines take far longer than subsequent lines after each prep,
  check the backend log for `torch.compile` and `bench[generate]`. Compare
  the same seeded audition phrases and references with and without compilation,
  including a fresh model load for each. Record the time spent on synthesis,
  the queue wait and the QA time separately. Listen to both results. A fixed
  seed does not guarantee identical audio across execution modes.
  For repeated cold starts on a rental, try `cloud_setup.sh --eager-tts` at
  setup time. On a running rental the equivalent command is
  `curl -fsS -X PUT http://127.0.0.1:3900/api/settings/perf/torch-compile-disabled -H 'Content-Type: application/json' -d '{"enabled":true}'`.
  This is a backend-wide preference. Send `{"enabled":false}` to restore
  compilation eligibility. Both changes apply on the next model load.
  Keep a warm backend for consecutive renders when possible.

## Driver updates and OCR

- **After an NVIDIA driver update, restart the backend.** A backend that was
  running during the update keeps "CUDA out of memory" errors on an empty GPU
  and silently runs Whisper on the CPU.
- **Check the first OCR inference on NVIDIA.** The CUDA provider can appear
  in ONNX Runtime's provider list even when the driver cannot run its kernels.
  Check the log of `media.py subs` for `CUDA failure 35` or a fallback to
  `CPUExecutionProvider`. A failed initialization can leave a CPU scan
  holding the GPU lock. Use the same pinned CUDA 12 wheel as the runner for
  manual scans. When updating the pin, test an actual frame on a CUDA 12
  driver before starting a batch.
- **CPU OCR needs bounded inference pools.** `media.py signs` always reads on the
  CPU, with plain `onnxruntime`: one thread a frame and as many frames at once as
  two thirds of the cores, which reads 2.5 times as fast as one frame at a time on
  four threads. One scan uses what the renders can spare, so don't run two.
  `media.py subs` without CUDA caps each inference pool at four threads. Limiting
  OpenMP alone does not limit ONNX Runtime's own pools. On an integrated GPU, keep
  these memory-intensive tasks sequential as described below.
  If a single frame takes minutes, time frame decoding and recognition separately.
  When recognition accounts for the delay, try an isolated CPU process that sets
  `session.set_denormal_as_zero` to `"1"` on the ONNX session options before
  RapidOCR creates its first session. This can speed up models that calculate
  extremely small floating-point values. Compare the text and boxes on the
  same frames with a known-good scan before using that process for a whole part.

## Transcription runtime

- **Check which runtime will transcribe.** VoiceStudio can use PyTorch Whisper
  on ROCm. The directing scripts call faster-whisper directly. Check
  `ctranslate2.get_cuda_device_count()` in the Python environment that runs
  them. When it returns zero, their automatic device selection uses the CPU.
  In that configuration the tools that only listen (`audio.py words`,
  `cast.py voices check`, `qa.py lines`, `qa.py transcribe`, the window check in `qa.py fit` and
  `generate`, `audio.py draft` with its speaker embeddings) don't wait for the GPU
  lock and run beside a render. They take the CPU instead: on a 12-core laptop
  a draft took about 10 minutes a 3-minute part, and two of them at once each
  ran at half speed. The OmniVoice renders and the separation stay on the GPU.
  Running `qa.py lines` beside a render doesn't pay on an integrated GPU, which
  shares the system's memory with the CPU. On a Radeon 890M, renders beside a
  check ran 1.9-2.4x slower and the check 1.7-2x slower, though the CPU was
  only half busy and the check ran below normal priority. A two-part test dub
  in both voices took 2 h 27 min that way against 2 h 9 min with each check
  in turn. An actor line also ran past VoiceStudio's 300 s batch limit
  ("Generation failed"), and IndexTTS then started in CPU mode until
  `scripts/backend.py restart`. So `dub_anything.py` runs each check in turn
  there too. `qa.py lines` and `qa.py transcribe` hear in int8 there: on the CPU CTranslate2
  turns large-v3's float16 into float32, and int8 heard a part's 48 takes in
  280-290 s instead of 450 s (the American voice's in 315 s instead of 435 s),
  flagging the same lines in all 96; ten transcripts were a word or a comma
  apart. Takes heard in float32 before are heard again once.

## Speaker detection and integration

- **Speaker detection.** Automatic diarisation can merge similar voices or
  split one speaker. Confirm casting with multiple signals. Sortformer can't
  handle clips over 120 s or more than 4 speakers, ignores
  count hints, and has CC-BY-NC weights.
- **VoiceStudio integration (`vendor/VoiceStudio`).** The fork supports
  per-line voice/emotion/seed conditioning with matching cache fingerprints,
  and preserves echo/PA reverb tails. Its Windows AMD compatibility shims cover
  the verified legacy `2.9.1+rocm7.13.x` build only. Current upstream supplies
  the source-language hint, CPU float32, IndexTTS speed control, the
  external-stems upload and job forking, and its atomic publication rules keep
  failed or cancelled renders from replacing published takes. See the fork's
  maintenance notes before changing that policy.

## IndexTTS on AMD

- **On an AMD GPU, check that IndexTTS is on it.** "CPU mode" in `backend.log`
  after the sidecar spawns means it is running on CPU (see [Windows setup](../setup/windows.md)); a line then takes about
  a minute.
