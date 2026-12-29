# Run a dub by hand

[Workflow](README.md) · [Commands](../reference/commands.md) · [Tool environments](../setup/environments.md)

## Run a job

The scripts are plain Python, so you can drive a dub yourself and write the
directed scripts by hand. With VoiceStudio's Python
(`$py = ".\vendor\VoiceStudio\.venv\Scripts\python.exe"`),
`scripts/dub_anything.py` runs the machine work of a whole dub:

```powershell
$py = ".\vendor\VoiceStudio\.venv\Scripts\python.exe"
& $py scripts\dub_anything.py new D:\videos\my-video.mkv --voices both --director-model manual   # a job named my_video
& $py scripts\dub_anything.py run my_video --watch   # prep, then render each part marked ready
```

Leave the watcher running. In a second PowerShell window at the repository
root, write `work\jobs\my_video\parts\NN\script.json` for each draft.
Check each part, review any changes and mark it ready.

```powershell
$py = ".\vendor\VoiceStudio\.venv\Scripts\python.exe"
& $py scripts\qa.py check my_video-01
& $py scripts\qa.py check my_video-01 --ready
& $py scripts\dub_anything.py status my_video
```

Everything the job makes, from the split parts to the cast and each part's
script, stays in `work\jobs\my_video\`, and VoiceStudio's folders for it are
named `my_video-01`, `my_video-02` and so on.

## Run one step at a time

You can run the [workflow](README.md) one step at a time. Use
`& $py scripts\audio.py --help` to list audio tools and
`& $py scripts\audio.py draft --help` to check the arguments for a draft.

1. Split the video with `media.py split` and prepare each part with `dub.py prep`.
   For subtitle-only parts, run `audio.py separate` after prep. Dub prep runs it automatically.
2. Read burned-in captions with `media.py subs` when needed. Run `audio.py draft`
   and get a second opinion with `audio.py second`.
3. Direct each part and run `qa.py check`. If many of one character's fallback
   lines sound wrong, try another reference with `cast.py voices fallbacks`,
   `cast.py voices build` and `cast.py audition`.
4. Render each part with `dub.py generate --match-level` and check takes with
   `qa.py lines --reroll`. Review the results before assembly and delivery.

Use a separate working copy as input to `media.py deliver` because it replaces its input.
Run these commands from the repository root. For a split movie repeat the part
steps for every part before assembly.

Set `$py` as above and start the backend with `& $py scripts/backend.py start`.

```powershell
& $py scripts\media.py split videos\video.mkv               # split at pauses
& $py scripts\dub.py prep videos\video-parts\video-01.mp4   # upload, separate, transcribe
& $py scripts\audio.py draft video-01                       # careful transcript, suggested cast
# write work\video-01\script.json and the cast in work\voices.json
& $py scripts\qa.py check video-01                          # review timing before rendering
& $py scripts\dub.py generate video-01 --match-level        # clone, time, mix, export
& $py scripts\qa.py lines video-01                          # check each rendered line
& $py scripts\media.py assemble video                       # one video with both audio tracks
New-Item -ItemType Directory -Path work\video\source
Copy-Item -LiteralPath videos\video.mkv -Destination work\video\source\video.mkv
& $py scripts\media.py deliver work\video\source\video.mkv actor=videos\video-parts\dubbed\video.dubbed.mp4 --director-model manual --voice-models omnivoice
```

Separation, OCR and second opinions start themselves in [their own environments](../setup/environments.md).
