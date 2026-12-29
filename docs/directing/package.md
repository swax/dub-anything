# Package and clean up

Part of [directing a dub](README.md): read its file formats and workflow overview first.

## 6. Package

```powershell
& $py scripts\media.py assemble episode --parts 1-4      # or: scripts\media.py assemble <clip> for an unsplit clip
```

This produces one MP4. When the range starts at the beginning, assembly
copies the source video stream. A later start requires a frame-accurate
re-encode. Audio 1 is the dub (default) and audio 2 is the original
soundtrack. The subtitles are English (the dub's text) and Japanese (the
corrected original), both including `captions`. Any text subtitle tracks already
in the source are kept, and `--sub file.srt:lang[:title]` adds more (for example
official subtitles). It also writes sidecar `.en.srt` / `.ja.srt` files.
`--voice american` assembles the American renders instead.

In a split job, a script with `"lines": []` always selects the original
part's audio. An older mix can remain on disk if you changed that decision
after rendering. You can keep captions and translated signs in the script.

### Room tone

Between the lines the original soundtrack plays, with the hiss, hum and air of the
place. Inside a window only the separated background does, and the separator
often takes that air for part of the voice. The room then goes out at every line and
comes back after it. Assembly puts it back: noise with the spectrum and level
of the original's quietest moments around the line, only inside windows whose
background lies 6 dB or more under them ([finding 34](../research/quality.md#finding-34)).
Nothing between the lines changes and nothing renders again.
`scripts/audio.py room <part>` lists those windows and both levels.

It adds nothing in a room too quiet to miss, nor in a place louder than
−40 dBA: noise can't stand in for a crowd or an engine. `NOT STEADY` in the list
marks a window where the original itself gets 10 dB quieter than that in a pause.
The separator took a chant, music or passing traffic there, and nothing is added:
[carry it on](ambience.md#a-chant-or-song-that-stops-under-a-line). When you can hear the mix, listen there
across a pause between English lines. An optional top-level
`room_tone` list in a part's `script.json` restores short stretches from
elsewhere in the part. Leave it out unless you have heard a dropout and a
suitable source. Windows under an entry are left to it, and an empty list turns
the automatic repair off for the part.

```json
{"room_tone": [{"source_start": 3.5, "start": 12.6, "end": 14.8, "gain_db": -14}]}
```

This takes 2.2 seconds from the same rendered part at 3.5 seconds and fades
it in and out under 12.6–14.8 seconds. The source must be clear of scripted
lines and captions. Listen for other recognizable words, laughs, distinct
effects or music before reusing it. Each entry needs at least 0.1 seconds
inside the part and a gain of 0 dB or lower. The dry mix stays at full level.
Check for clipping and repetition. Preview with `media.py assemble <slug> --parts
N-N --out <scratch-path>.mp4` and listen on both sides of the edit.
Changing only room tone requires reassembly, with no speech regeneration.

### A song under the dialogue

A song with vocals under a narration loses its singer inside each dialogue
window and gets them back in every pause. Short pauses then flicker with
half words of singing. Look for it where `audio.py edges <part> --outside` reports
the voice going on 800+ ms from line after line. A top-level `voice_free`
list keeps the singer out for a whole stretch:

```json
{"voice_free": [{"start": 41.2, "end": 58.0, "fade": 0.4}]}
```

Assembly takes the separated voice out of the finished mix between the lines
there, fading over `fade` seconds (0.3 by default) at both ends. Start a little
before the first line and end a little after the last, so the song fades
instead of cutting. Leave longer passages where only the singer is heard out of the list.
Gasps and other wordless sounds in those pauses go too. An entry can't cover a caption. It
needs the part's separated stems, so reassemble before cleanup.

### Where parts meet

Every part is exported on its own, so its sound isn't whole at either end:

- The backend ends a part's sound with its picture. The two are equally long but for the
  rounding of the cut, and an export whose sound is a fraction of a millisecond longer loses
  the encoder's last frame, up to 23 ms. On five films nearly half the parts did. Each left a
  short silence before the next part, a faint tick where the place itself isn't silent.
- The encoder starts a part from nothing, so its first few milliseconds aren't exact. On the
  same films that, or a dropout of 1 or 2 ms, was a small click at one join in fourteen.

The original sound plays there anyway, so assembly lays the source's over the last and first
10 ms of the parts, in one piece across each join, and over the whole of a lost end. Its log
says at how many joins. It lines the two up by the sound beside the join, so with lines close by
on both sides it only fills a lost end. A line that reaches the join keeps the original out,
because the actor may still be speaking in it. Five films taken apart and assembled again had
44 flaws at their 153 joins without this step and none with it.

`scripts/qa.py film` [looks for both](qa.md#check-the-finished-film), also in a film delivered
before this. Mend them there without rendering anything:

```powershell
& $py scripts\media.py mend "<title> (dubbed).mkv" work\jobs\<slug> --out "<title> (mended).mkv"
```

It takes the original sound from the film itself, encodes a few seconds around each flaw and
exchanges only the audio packets that the repair reaches, each for one of the same size. Every
other byte of the film stays as it is, but for the checksums over those packets. It needs the
job's `parts.json` and scripts, so it works on an archived job but not after those are gone.
Without `--out` it only lists what it would do, and it names a join it leaves because a line
plays there. Run `qa.py film` on the copy before it takes the film's place, and put its new
SHA-256 in the job's records.

### Deliver the assembled tracks

```powershell
& $py scripts\media.py deliver <job-local source video> actor=<actor assembled.mp4> american=<american assembled.mp4> --director-model "<model ID>" --voice-models "<engines used>"
```

`media.py deliver` puts the dubs into its input file, so give it a **job-local working
source copy** for stream verification before library publication
(`dub_anything.py new` makes one in `bulk/media/source/`). It puts each
voice's English track first (the default voice's plays; with both, the actor's),
then the source's own audio and subtitles untouched, with English subtitles per voice and
the Japanese transcript. Attached fonts and chapters stay. Every copied stream is checked
against its input before the new file replaces that working copy as `<title> (dubbed).mkv`,
and one that Matroska can't hold is named in the log. Delivering again
replaces the dub tracks a "(dubbed)" file already has. `dub_anything.py` does both
steps when every part is done.

At intake, pass the directing session's exact model ID to
`dub_anything.py new <video> --director-model "<model ID>"`. For a new dub,
delivery writes the following Matroska container tags and reads them back
before publication.

| Tag | Value |
|---|---|
| `DUB_TOOL` | `Dub Anything` |
| `DUB_ANYTHING_VERSION` | Build identifier `git-<first 12 characters of the commit>` |
| `DUB_ANYTHING_COMMIT` | Full Git HEAD of the Dub Anything checkout used for packaging |
| `DUB_DATE` | UTC packaging date in `YYYY-MM-DD` format |
| `DUB_DIRECTOR_MODEL` | Model ID supplied by the director |
| `DUB_VOICE_MODELS` | Speech engines from the parts' render receipts, including voice conversion |
| `DUB_SOURCE_LANGUAGE` | Source language code, e.g. `ja` |
| `DUB_TARGET_LANGUAGE` | Dub language code, e.g. `en` |
| `DUB_VOICE_MODES` | Comma-separated modes in audio track order, default first |

An unavailable identifier is recorded as `unknown`. To inspect the tags, run
`ffprobe -v error -show_entries format_tags -of json "<library video>"`.
The same values are in `job.json` under `delivered.metadata` and in the report.
Players that display only standard fields can show a summary in `COMMENT`.
Delivery preserves an existing source comment and refreshes an earlier
generated summary only if the text is unchanged.

Older files can have fewer tags. When adding tags to a finished dub, use
its original date, commit and model records. Verify the streams, timing and
new file hash, then update the publication receipt and report.

### Library filenames

Use `<title> (dubbed).mkv` for both local and cloud dubs. The
[`delivered_name` helper](../../scripts/dubbing/media/deliver.py) works from
the library input. It strips trailing remaster, restoration and format labels
in parentheses or brackets and adds ` (dubbed)` exactly once. Keep years,
original-language titles, readings and distinct cuts. Published sidecars share
the finished movie's stem.

| Library input | Published dub |
|---|---|
| `Film (1990) - 作品 (Digital Remaster).mp4` | `Film (1990) - 作品 (dubbed).mkv` |
| `Film (4K Restoration).mkv` | `Film (dubbed).mkv` |
| `Film (Director's Cut) (dubbed).mkv` | `Film (Director's Cut) (dubbed).mkv` |

The runner stages the delivery under a hidden name in the library folder,
checks its SHA-256 and verifies the input against the intake hash or this
job's prior publication receipt. When the name changes, publish and verify
the new path and recheck the old file before removing it. If the input already
has the final name, replace it atomically. Stop on a changed source or a
conflicting destination, including two editions that resolve to one title.

Retries recognize published files by hash. When revising an older dub, the
previous receipt can identify an unsuffixed MKV or a name that still has a
remaster label. Preserve unrelated files. Jobs without intake hashes keep
the source. Subtitles-only jobs still publish `<name> (subtitled).mkv` and an SRT.

The final library path and SHA-256 are in `job.json` under
`delivered.published` and in the report. Record both in the job's `NOTES.md`
and link the library file at handover.

### Check subtitles and playback

When any part has `signs` or `subtitle_layout`, `media.py assemble` also writes the
English track styled (`.en.ass`: the dialogue, with each sign placed by its
text, `ass.py`) and the signs alone (`.signs.ass`, only when signs exist).
The Matroska delivery uses these ASS tracks to preserve positioning. The
English tracks are then the styled ones, and the signs-only track follows
them, marked forced, for watching the dub with subtitles off. A player has to
render ASS subtitles to place them (mpv and VLC do, with libass).

Subtitle presence and a correct extracted ASS file do not prove playback works.
Long overlapping signs can hold back later packets during packaging; a player
then receives dialogue after its display time, although offline extraction and
preview rendering still recover it. Delivery disables early interleave flushing
(`-max_interleave_delta 0`) and checks the new tracks' packet positions against
the video before replacement. Check the packaged track, including dialogue
under a persistent label, rather than relying only on per-part previews.

The runner [checks the finished film's sound](qa.md#check-the-finished-film) by itself.
For an independent package check, compare the extracted original-language
transcript's text and timing with the assembled sidecar. Compare styled ASS
dialogue together with every used style and layout setting. At audio joins,
check aligned level and residual error as well as correlation: a uniformly
quieter copy can still correlate perfectly with its reference.
For exact checks of retained audio, decode both full tracks to a common sample
rate and slice by sample index. Separately seeking to each crop can shift its
sample alignment and give a false mismatch.
Even after full-track decoding, resampled audio can need sub-sample alignment,
especially for bright sounds. Preserve the coarse result and refine alignment
with band-limited interpolation before judging a mismatch; keep the level,
residual and correlation limits unchanged.

For a join between original-audio parts, independently resampling each input
can reset the resampler's phase at the cut. If both sides pass separately but
their combined reference fails, reconstruct the adjacent inputs with assembly's
actual trim, timestamp reset, padding and concat filters at their native rate,
then resample the continuous result. Compare that reference with the final
track from sample zero, without fitting separate shifts to the two halves.
Keep the first comparison, exact filter command and input hashes as evidence;
the same correlation, level, residual and lag limits still apply.

Every subtitle track, a dub's included, is timed for reading as it's assembled
([`reading.py`](../../scripts/dubbing/subtitles/reading.py)), and a line longer than about 42 letters is broken in
two near its middle.

## 7. Storage cleanup

Every delivered dub or subtitle job needs a recorded storage outcome. While
the listener is reviewing it, keep the takes and evidence, record cleanup as
pending in the job's `NOTES.md`, and report the retained size. After acceptance or
an explicit cleanup request, finish the authorized cleanup in the same task.
The delivery flag alone does not establish listener acceptance. An idle
machine does not establish that an unfinished job has been abandoned.

1. **Check what must survive.** Everything at the top of the job's folder
   stays: scripts, transcripts, states, reports, notes, the cast with its
   `voices/*.wav` (later jobs may borrow them) and `scratch/`. So do the
   published library video, VoiceStudio voice profiles,
   installed engines, Python interpreters and downloaded models. Check that
   shared voice references have been materialized before retiring their source
   jobs, and that no retained job's paths point into this one's bulk. Stop or
   wait for job watchers and backend tasks before deleting their files.
2. **List, then delete.** `scripts/dub_anything.py cleanup <slug>` prints what
   the job keeps and what it can delete, with sizes (a hard-linked file counted
   once): the job's `bulk/` (the source copy, split parts and renders, per-line
   references, kept takes, sign sheets, logs) and VoiceStudio's folders for its
   parts (every `dub_jobs/<slug>-...`, with their `exports/` history). It checks
   the published video and each sidecar against their recorded hashes.
   A receipt for sidecars alone cannot verify the video. With
   the user's acceptance or cleanup request, `cleanup <slug> --delete` deletes
   exactly that list, only the job's own folders and never through a link, and
   records `cleaned` (when, bytes freed) in `job.json`. It refuses while the dub
   isn't verified in the library, since `bulk/` may hold the only copy;
   `--force` deletes anyway, for a job the user has explicitly abandoned.
   Deletion is permanent: rendering the job again needs a fresh prep. Record
   the result and the measured free-space change in the job's `NOTES.md`.
   Windows short names and case aliases are accepted as alternate spellings of
   the same directory; symlinks and reparse points, including parent junctions,
   are still refused before deletion.
3. **Review leftovers separately.** Inventory jobs left from earlier cleanup or
   experiments on their own; a folder's age is not proof it is unused. Keep
   requested review clips and experiments out of `bulk/` (in `scratch/`).
4. **Review dependency caches separately.** Once all users of the cache are
   idle, `uv cache prune` removes dangling entries and cached environments.
   A broader, authorized `uv cache clean` clears regenerable package and
   environment caches; later tools may need downloads and environment rebuilds.
   Keep uv's Python installation directory, existing project/engine virtual
   environments, the model cache and voice data. Follow the same authorization
   and inventory discipline for retired experimental model downloads.

Windows hard links can make folder totals greatly exceed the unique stored
data. Removing one cached link does not reclaim a file still linked into an
installed environment. Count file identities and link counts when estimating
reclaimable bytes, and report the measured free-space increase after cleanup.
Keep source-specific inventories and measurements in ignored `work/` files.
