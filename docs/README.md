# Dub Anything documentation

For a first dub, start with [the user guide](../README.md#getting-started).
The [agent instructions](../AGENTS.md) cover what to verify and when to involve the user.

## Find a guide

| Task | Start here |
|---|---|
| Set up a local machine | [Setup](setup/README.md) · [Windows](setup/windows.md) · [macOS](setup/macos.md) · [Linux and WSL](setup/linux.md) · [Models](setup/models.md) · [Tool environments](setup/environments.md) |
| Run on a rented GPU | [Rental and consent](cloud/README.md) · [Provisioning](cloud/provisioning.md) · [Operation and teardown](cloud/operations.md) · [Watchdog and recovery](cloud/recovery.md) |
| Direct a video | [Workflow](directing/README.md) · [Languages and pairs](languages/README.md) · [Gotchas](directing/gotchas.md) · [Parallel directing](directing/parallel.md) · [Manual commands](directing/manual.md) |
| Prepare a script | [Prep and casting](directing/prep-and-cast.md) · [Translation and timing](directing/translate.md) · [Subtitles only](directing/subtitles.md) |
| Choose a voice and mix | [Render](directing/render.md) · [Voice modes](directing/voice-modes.md) · [References and auditions](directing/references.md) · [Ambience](directing/ambience.md) |
| Review and finish | [QA and previews](directing/qa.md) · [Packaging and storage](directing/package.md) · [Troubleshooting](directing/troubleshooting.md) |
| Look up a command or file | [Commands](reference/commands.md) · [Job layout](reference/job-layout.md) · [Script format](reference/script-format.md) · [Voice format](reference/voice-format.md) |
| Understand a decision | [Research findings](research/README.md) · [Short-take experiments](directing/shorttakes.md) · [QA pilot](plans/qa-triage-pilot.md) |
| Work on the code | [Package map and tests](../scripts/README.md) · [Add a language](languages/README.md#adding-a-language) · [Roadmap](roadmap.md) |

## How it works

1. **Split** the video into ~3-minute parts at pauses in speech.
2. **Separate** the voices from the music and effects (Mel-Band Roformer).
3. **Transcribe** each part with Whisper large-v3, with two other recognisers
   as a second opinion, and burned-in captions where there are any.
4. **Cast** each line by matching voices across the whole video, checked
   against video frames.
5. **Direct** (the agent): correct the transcript, translate, and time every
   line to the actor.
6. **Voice** each line. The actor's voice: OmniVoice clones the actor, prompted
   with their own delivery of that line. American: IndexTTS speaks native
   English following the actor's delivery, and Chatterbox converts it to the
   actor's voice.
7. **Fit, mix and check.** Each take is re-timed to end where the actor stops,
   mixed over the original background, and transcribed back to catch garbled
   words.
8. **Deliver** the verified [`<title> (dubbed).mkv`](directing/package.md#library-filenames) to your library. Video and audio are
   stream-copied, and each copied stream is checked before the file is replaced.

<details>
<summary>View the pipeline diagram and rendering instructions</summary>

![How a dub gets made](process.png)

The diagram is [docs/process.jg](process.jg), a
[Jumpgate](https://github.com/swax/jumpgate) file. It is rendered with
`npm run render -- <path>/docs/process.jg --width 1800 --height 2700` from
Jumpgate's `packages/jumpgate`.

</details>

## Runtime and usage

A short clip takes minutes. A 90-minute video with the actors' native accents
took 4.1 hours of machine time on a laptop RTX 4090, nearly all of it on the
GPU: about half preparing the parts and two fifths rendering and checking the
voices. Adding an optional American English audio track brings the total to
about seven hours. The agent directs while the renders run, and on a long
video it can split the directing across helper agents.

A 16 GB NVIDIA card can run every stage locally; GPU tools take turns.
Apple Silicon uses Metal (MPS)
acceleration. AMD runs through AMD's ROCm build of PyTorch and is slower: on a
laptop's integrated Radeon 890M, 15 minutes of video took about three hours of
machine time, and the American English track about 2.7 hours more, a third of
it checking the takes with Whisper on the CPU. A 90-minute video would run
overnight or longer. Integrated
graphics share the system's memory, so give them 32 GB of RAM or more.

Subtitles alone take about half the machine time of a dub, since no voice is
rendered or checked and the voice engine's own transcription is skipped. A
30-minute video took 41 minutes, two thirds of it reading the text in the
picture to translate it; without that step, it's about 15 minutes per half hour
of video. It was delivered 43 minutes after the job started, directing
included.

The agent's side takes a lot of tokens. Directing a 15-minute video (five
parts, about 190 lines) took about 175 agent turns: about 0.2M output tokens
and 0.4M new input tokens, plus about 110M input tokens read back from the
prompt cache, since every turn re-reads the conversation so far. A 90-minute
video has about six times the lines, which the agent shares out among helper
agents. On a smaller plan, expect to hit its usage limit partway through a long
video; the job keeps its progress, so ask the agent to carry on once the limit
resets.

## Other languages and hardware

Ask for a language pair that isn't here yet, and your agent adds it as part of
the job. The voices aren't the limit: VoiceStudio clones voices in hundreds of
languages. What's new for each language is what the scripts know about it: the
phrases Whisper hallucinates in it, the recognisers that give second opinions,
and how QA compares a take with its line. That lives in one module,
`scripts/dubbing/languages/<code>.py`. The agent writes it, then checks the pair on a
short test dub before adding it, as
[the language guide](languages/README.md#adding-a-language) describes.

**Share new languages if you'd like.** Ask your agent to open a pull request
with its module, its notes (`docs/languages/<code>.md`) and the pair's entry in
`PAIRS`, so the next person gets it ready-made.

The models run on Metal MPS (on Apple Silicon macOS), CUDA (on Windows/Linux)
or ROCm (AMD Radeon on Windows; Whisper stays on the CPU there) and fall back
to the CPU without them, slower. Video is encoded with
Apple VideoToolbox on macOS, NVENC on Windows/Linux when NVIDIA is present,
else x264. Platform differences (paths, desktop app runtime detection, GPU locks,
audio separation environments) are handled automatically across macOS, Windows
and Linux.
