# Voice format

[Job files](job-layout.md) · [Casting](../directing/prep-and-cast.md#2-cast) · [Choosing references](../directing/references.md)

## voices.json

```json
{
  "speaker_1": {
    "from": "episode-01",
    "clips": [[10.25, 13.95], [46.75, 48.65], [167.3, 174.2]],
    "ref_text": "<exactly what is said in those clips, in order>"
  }
}
```

`from` names a prepped clip. Its separated `vocals.wav` supplies the audio.
A clip can also come from any other prepped part, written `["episode-03", 81.2,
84.9]`, so a bit part can pool clean lines from every part it appears in.
`dub.py` joins the clips (with 0.3 s gaps) into the job's `voices/<key>.wav` and
creates a VoiceStudio profile on first use. Changing a voice's entry re-renders
every line that voice speaks, in every part, final ones included: `run` takes
them up again, and `status` shows them as `a voice changed`. A voice other
lines only fall back to counts the same way. To give a character a better
voice without re-rendering parts already approved, add it under a new key
(`speaker_1_v2`) and use that from then on. A remark is the exception: a
`note` in an entry (who the character is, why these clips) is for the record
and changes no take.

## Borrowing an earlier cast

Each job has its own cast. A later episode can borrow an earlier one's:
`dub_anything.py new <video> --voices-from <earlier slug>` lets its scripts use
the earlier job's voices as they were built there, read-only. A new voice goes
in the new job's own `voices.json`, under a key the borrowed cast doesn't use.
A borrowed voice is the lender's `voices/<key>.wav`, never cut again. The speaker
matcher uses each saved recording as one sample, including when the lender's
stems are gone. Keep the lender's `job.json`, `voices.json` and matching WAVs
together when moving a cast to a rental. `new` says how many of the lender's
voices have that file; one that doesn't can be used only while those stems are
still there. From a job made before each job had its own cast, the voices
borrowed are the shared `work/voices.json` entries cut from that job's parts.

## Fallbacks

A character can have a second reference for the lines that can't use their own original, added with
`--fallback-of` (see [Choose a conversational fallback](../directing/references.md#choose-a-conversational-fallback)). Its entry
names the character: `"register_of": "speaker_1", "register": "conversation"`. Casting,
pace estimates and QA treat it as the same character; only the delivery
differs.
