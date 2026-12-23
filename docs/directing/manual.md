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
& $py scripts\check.py my_video-01
& $py scripts\check.py my_video-01 --ready
& $py scripts\dub_anything.py status my_video
```

Everything the job makes, from the split parts to the cast and each part's
script, stays in `work\jobs\my_video\`, and VoiceStudio's folders for it are
named `my_video-01`, `my_video-02` and so on.

## Run one step at a time

The steps `scripts/dub_anything.py run` takes can be run one by one
(see the [workflow](README.md)): `split.py`, `dub.py prep` (it runs
`separate.py`; subtitles-only parts need it run after), `subs.py`, `draft.py`, `second.py`, then per part `dub.py generate
--match-level` and `lineqa.py --reroll`, and `assemble.py` and `deliver.py` at
the end, each from `scripts/`. Only when many of a character's fallback lines
sound wrong: `scripts/register.py report`, `build`, `route --apply`, `check`.

Use a separate working copy as input to `deliver.py` because it replaces its input.
Run these commands from the repository root. For a split movie repeat the part
steps for every part before assembly.

Set `$py` as above and start the backend with `& $py scripts/backend.py start`.

```powershell
& $py scripts\split.py videos\video.mkv                    # long video -> parts at pauses
& $py scripts\dub.py prep videos\video-parts\video-01.mp4  # upload, separate, transcribe
& $py scripts\draft.py video-01                            # careful transcript, suggested cast
# write work\video-01\script.json and the cast in work\voices.json
& $py scripts\dub.py generate video-01 --match-level       # clone, time, mix, export
& $py scripts\lineqa.py video-01                           # check each rendered line
& $py scripts\assemble.py video                            # one video with both audio tracks
New-Item -ItemType Directory -Path work\video\source
Copy-Item -LiteralPath videos\video.mkv -Destination work\video\source\video.mkv
& $py scripts\deliver.py work\video\source\video.mkv actor=videos\video-parts\dubbed\video.dubbed.mp4 --director-model manual --voice-models omnivoice
```

Use each tool’s [own environment](../setup/environments.md) for separation, OCR and second opinions.
