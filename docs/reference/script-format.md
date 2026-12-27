# Script format

[Job files](job-layout.md) · [Voice format](voice-format.md) · [Translate and time](../directing/translate.md)

## script.json

```json
{"lines": [
  {"start": 4.30, "end": 5.90, "voice": "speaker_1", "ja": "こんにちは", "text": "Hello."}
]}
```

## A script as rows

A part's JSON repeats its field names on every line. `<part>/script.txt` says the
same in a row a line, and `scripts/dub.py write <part>` builds `script.json` from it:

```text
# Anna comes home
1.0 2.25 anna | ただいま | I'm home!
4.5 6.0 ben | おかえり | Welcome back! | listen=said off screen; could be the neighbour
cap 9 10 | ハロー | Hello
sign 11 14.5 0.2,0.1,0.8,0.3 | 春の市 | Spring Fair | place=below
free 20 30 0.4
layout 11 14.5 | top=0.6
render predict_speed=false
```

The last column takes any optional field below. `cap` is a [caption](#captions), `sign` a
[sign](#signs) with its box, `free` a [`voice_free`](#songs-under-the-dialogue) stretch with its
fade, `layout` a [`subtitle_layout`](#subtitle-placement) entry. The command fills in the
render settings of a new actor part, each voice's fallback from the cast and a
`take` for repeated words. It names each row it can't read, a misspelt field
included, and then writes nothing. `--draft` prints the machine draft in this
form to translate, with [how much text fits each line](../directing/translate.md#3-translate-and-time).
A `script.json` that wasn't built from rows, or was edited
since, is left alone: `--export` turns it into rows first. A new script loses its
`ready` mark until it is checked again, unless only `sign` or `layout` rows changed:
the dialogue then stays as it was checked, with the windows `qa.py check` moved.
`qa.py check` writes changed rows itself before it checks them, and stops at rows it can't
read, so a part is never marked ready with an older wording than its rows.

### Rows that answer the draft

What the draft got right needs no repeating. A row that starts with a single time names the
drafted line that starts then, and takes its window and original words:

```text
1 anna | I'm home!
4.5 4.4- ben | おかえり | Welcome back! | listen=off screen
7.1+8.2 ben | Cold out, wasn't it?
11 cap | Hello
13 -
```

The second row moves the window's start (`4.4-6.2` sets both ends, `-6.2` the end) and
corrects what was said. `7.1+8.2` makes one line of all those from 7.1 to 8.2. `cap` leaves a line
in the original with a caption, and `-` without one. A spoken row always names its voice:
the draft's is a guess, and changes as the cast grows. Rows with two times mix with these as they are.
Once a script has one short row, every drafted line needs a short row or a whole one over
at least half of it, so none is forgotten. If the draft is made again with other words or
times, `qa.py check` writes the part again.

### Names the voices misread

`say.txt` in the job's folder, beside its `NOTES.md`, lists words to spell another way
for the voices, a row a word:

```text
# as written | as the voice should get it
Anneke | Ah-neh-keh
Miné | Mee-neh
```

`dub.py write` gives each line that has one a `say`: the whole line in that spelling, which
only the voice gets. `text`, the subtitles, QA and the take's ID keep the word as written.
A word counts whole and as it is capitalised, "Anneke's" included. Set `say=` on a row
to spell that line your own way. After a change in the list, the parts with
that word are written again by `qa.py check`, and only its lines are rendered again. The
American voice uses the same spellings, except on a line with a wording of its own (`text_us`).

### Change rows in several parts

After a review, `scripts/dub.py edit <slug> <list>` makes every change in one step.
The list names a part, then each row by its start as it stands and what becomes of it:

```text
05
12.4 => ~ Where have you been?
31.08 => @ 31.3 33.1
33.4 => @ 33.5 34.9 ~ Come in.
40.2 => + listen=mumbled; line_ref=false
44.2 => 44.2 45 anna | ねえ | Say! // 45.1 47 ben | 何? | What is it?
cap 61 =>
```

`~` gives a row other words, `@` another window, `+` sets fields (`listen=` clears
one). Anything else replaces the row, by several with `//` between them or by none.
A row that isn't there, that two rows start with, or that can't be read stops the
whole list before a file changes. `--folder` is where `parts/NN/script.txt` are when
you direct a rented box from another machine. Check the parts it names next.

## Spoken lines

- `start`/`end`: the window the English line may occupy.
- `voice`: a key in `voices.json`.
- `ja`: the corrected original. The field is named for the source language:
  `en` when dubbing from English, `es` from Spanish, `fr` from French, `ko` from Korean, `zh` from Chinese (see the
  [language notes](../languages/README.md)).
- `text`: the English that is spoken (the dub's language: Japanese, Spanish or Cantonese
  when dubbing into it).
- `say` (optional): the line as the voice gets it, where it would misread the spelling in
  `text`. Usually filled in from [`say.txt`](#names-the-voices-misread).
- `instruct` (optional): OmniVoice tags, comma-separated, from a fixed
  vocabulary only. The useful one is `whisper`; the others cover gender, age,
  pitch and accent. `dub.py` rejects anything else, because free text aborts the
  whole render inside VoiceStudio. There is no emotion control.
- `effect` (optional): VoiceStudio's voice processing for this line, overriding
  `--effect`. The options are `broadcast` (default), `raw`, `cinematic`, `warm`,
  `bright`, `podcast`, and from the pinned fork `echo` for flashbacks, `pa`
  for public-address announcements and `telephone` for a narrow-band handset.
  See [gotchas](../directing/gotchas.md).

### Identity and references

- `attenuate_db` (optional): decibels to take off this line in the mix, for a quiet
  aside that comes out louder than the actor's (see
  [Render](../directing/render.md)). The take stays as it is.
- `take` (optional): a number that gives a line repeated word for word its own
  take. VoiceStudio keys takes by the line's voice and text, so two identical
  lines in one part would collide. Repeated English replies with different
  original references need distinct take values; generation rejects a shared
  ID when it would make one line borrow the other's original audio.
  Check these identities again after shortening dialogue: two previously
  different sentences can become identical while retaining the same `take`
  value. Give the later occurrence an unused value before rendering.
- `keep_voice` (optional): `true` stops `scripts/cast.py register route` from moving
  the line to another of the character's references, e.g. when one of them can't
  say a word in it.
- `line_ref` (optional): `false` keeps the character's reference for this line
  instead of its own original (see [Render](../directing/render.md)). `"sure"`
  keeps its own original when the window check only finds the voice nearer
  another character: use it once the picture, pitch or story has settled who
  speaks. The check's other tests still apply
  (see [References](../directing/references.md)).
- `fallback_voice` (optional): a separate reference key in the assigned
  speaker's `register_of` family, used only when the line has no usable own
  reference. Overrides `render.fallback_voices`; it does not change casting.
- `ref_prefix` (optional): `false` uses only this line's original audio and
  transcript when its reference passes the source checks. It overrides the
  render block's choice; `true` adds the character's clips before the original.
  Rejected references still fall back to the character's clean reference.

### Timing and variants

- `actor_end` (optional): the checked time of the source actor's last sound,
  in seconds within the part, inside this line's window. Use only after inspecting
  the source when speech detection misses a shout or filtered announcement.
  It overrides the detected endpoint for `qa.py fit`, fill and timing reports;
  it does not move the window or prove that a reference is clean.
- `speed` (optional): a directed pace from 0.8 to 1.25, overriding automatic
  fill for this line. Use the recorded pace of a published take after checking
  its actual fit and handoffs when further automatic slowing overshoots. `1.0`
  keeps natural pace. Changed text or references still need fresh take QA;
  with both voices, check the override in each voice.
- `text_us` (optional): the English for the American voice when it needs to
  differ, usually fuller text for a line `scripts/qa.py fit --voice american` calls
  `SHORT?`. `dub_anything.py` renders that voice from a copy of the script in
  `<part>.us`.

### Listening notes

- `listen` (optional): why the user should check this line (a casting guess, a
  misheard word); `dub_anything.py` puts it in the report with the film time.
- `note` (optional): a remark for the record (why a window moved, what was
  tried).

`listen`, `note` and `notes` are remarks wherever they appear (a line, a
caption, a sign, the script, a voice): nothing renders from them. Adding or
changing one on a final part updates the report and leaves the part final and
the delivered file as it is. `text_us` renders the American voice only. Any
other change to a line renders its part again in each voice, re-using the takes
of the lines whose voice and words stayed.

## Ready and render settings

A top-level `"ready": true` tells `dub_anything.py` the part is directed
(`scripts/dub_anything.py ready <slug> <NN>`); it renders nothing before that.

A top-level `"render": {"line_ref": true, "fill": true, "dips": true, "cast_lines": true}`
records how the part is rendered (see [Render](../directing/render.md)). `scripts/dub.py generate`
writes it on the first run: new actor parts follow the [language pair](../languages/README.md). Older parts retain their previous settings to protect approved takes.
For a new part with tight windows, also set `"predict_speed": true` so its first
pass uses the estimated pace; failed first passes cannot supply takes to fill.

For a new Japanese to English actor dub set `"ref_prefix": false` explicitly. See [reference settings](../directing/references.md).

With `concise` timing (the default), each line starts at the window start. With
`fill` on, its pace is then adjusted so it ends where the actor stops (see
[Render](../directing/render.md)); otherwise it's spoken at its natural pace. It may run up to 0.3 s past
the end (`--overflow`). That allowance can reach a neighboring reply, so check
actual generated handoffs against the source. Outside all windows the original
soundtrack plays.

## Original audio and empty parts

A part with no lines at all (a commercial break recorded with the show, the
closing credits) gets a `script.json` with an empty `"lines"` list, and
`media.py assemble` uses its original audio. Such a part needs no `prep`; a part
without any speech (a silent channel card) gets one from `dub_anything.py` itself
when VoiceStudio finds nothing to transcribe. A scene
entirely in a third language is the same, with its `captions` (below) still in
the subtitles.
Keeping original audio is independent of translating visual text. With
`--signs` or `--auto-text`, every part still gets a text scan, including empty-line
parts, and delivery waits for those scans. Review film titles, credits,
introductory cards and other meaningful text even over music or silence.
Exclude unrelated commercial clutter only after reviewing the picture. When a
part's picture has nothing to translate (promos for other programmes after the
show, a staff roll), record that instead of scanning it:
`scripts/media.py signs <part> --none "<what it shows and why none of it is
translated>"`. It writes the same `signs.json` a scan would, with no candidates
and the reason, so the runner skips the scan and delivery doesn't
wait for it. Look at frames across the whole part first: a title card or a
next-episode notice can sit between two commercials.
An unprepped part can be scanned with `scripts/media.py signs <part>` in
[its environment](../setup/environments.md#run-a-tool-by-hand); it needs no voice
job or audio preparation (a video outside a job also needs `--video <part.mp4>
--source ja --target en`). The scan saves its
video and language metadata for later previews and assembly. Put translations
in that part's `signs` while leaving `lines` empty to preserve all its audio.
A trailer for the next film or episode, recorded with the show, is different: its
dialogue is the same cast, so dub it like the show with the same voices. Its title
cards and on-screen text need their own review too.

## Captions

A top-level `"captions": [{start, end, ja, text}]` list (`en` for `ja` dubbing
from English, `es` from Spanish, `fr` from French, `ko` from Korean, `zh` from Chinese) holds speech
that stays in the original audio but still belongs in the subtitles. Examples: dialogue already in
English, names, whispers, and bit parts too short to clone. `media.py assemble` adds the
list to both subtitle tracks.

## Songs under the dialogue

A top-level `"voice_free": [{start, end, fade}]` list keeps the original
soundtrack's voices out of the pauses between lines over a stretch, so a song's
singer doesn't flicker in and out. It changes the delivery and renders nothing (see
[Package](../directing/package.md#a-song-under-the-dialogue)).

## Room tone

Assembly puts the sound of the room back under lines whose background has lost it.
A top-level `"room_tone": [{source_start, start, end, gain_db}]` list copies it from elsewhere in
the part for the windows it names, and `"room_tone": []` turns the repair off for the
part (see [Package](../directing/package.md#room-tone)).

## Signs

A top-level `"signs": [{start, end, text, box}]` list translates text in the
picture: a title card, a diagram's labels, a page shown to be read. `box` is
where the original is, `[x0, y0, x1, y1]` as fractions of the picture (from
`media.py signs`). The English goes over it, or `place` puts it `above`, `below`,
`left` or `right` of the box, or `page`: from the box's top left corner,
left-aligned and wrapped in the box. Optional: `box_end` (the box at the end,
when the camera pans: the English moves with it, during `seen`, `[t0, t1]`, if
given; the candidate's `seen` holds the times of its two boxes, but a pan is
often shorter, so find it in the frames), `size` (relative font size),
`width` (the width it wraps in, as a fraction of the picture), `boxed` (a dark
box behind it, over busy writing), and `ja` and `note` for the record. A line
break in `text` starts a new line, and an empty line keeps groups apart: a
credits card reads better with each name under its role and a gap before the
next. Signs
render nothing and don't make a part render again; they change the delivery
(see [Package](../directing/package.md)).

## Subtitle placement

Subtitles keep clear of `signs` and of captions burned into the picture that
`media.py subs` read (`subs.json`) by themselves. When captions fill the bottom under most
lines, the subtitles live at the top and leave it only where something is there.

When subtitles would cover other graphics that stay in the picture, use
`"subtitle_layout": [{"start": 10, "end": 18, "top": 0.19}]` at the top level.
Times are within the part; `top` is a fraction of the picture's height, where
the top-centre of the subtitle sits. For a clear column beside scrolling
credits, add `"left": 0.68, "right": 0.97`. The cue wraps between those
picture-width fractions and sits halfway across the column. Preview the actual frames to find clear
space. Include the final cue's reading linger in the interval. An intersecting
cue uses this placement for its whole display; the last matching entry wins,
overriding automatic placement. This affects the styled translation track,
leaves plain SRT files plain, and does not render the voices again.
