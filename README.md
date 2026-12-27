# Dub Anything

Part of the Anything family: [Dub Anything](https://github.com/swax/dub-anything) · [Upscale Anything](https://github.com/swax/upscale-anything) · [3D Anything](https://github.com/swax/3d-anything)

Dub any video into another language **in each actor's own voice**, with
the original music and sound effects intact. An AI coding agent directs the dub line by
line. Processing can run on your computer or on a rented GPU.

You give it a video file and target language. The verified dub replaces that
file in your library as `my-video (dubbed).mkv`. The filename keeps the title
and year and drops trailing labels such as `(4K Remaster)`.
Every dub uses Matroska so subtitles
can be positioned on screen. The dub plays by default, the original audio is
one track away, and subtitles in both languages are included. The file's
[metadata](docs/directing/package.md#deliver-the-assembled-tracks) identifies
Dub Anything, its build and full Git commit, the dub date, languages, voice
modes, directing model and speech engines.

Or ask for subtitles alone: the same agent-directed transcript and translation,
timed for reading, with text on screen translated where it appears, as
`my-video (subtitled).mkv` plus an `.srt` beside it. Subtitles need no voice
engine running.

[Getting started](#getting-started) · [Language pairs](docs/languages/README.md) · [Documentation](docs/README.md) · [Commands](docs/reference/commands.md)

## Demos

| Japanese animation, dubbed into English | Japanese live action, dubbed into English |
|---|---|
| [![Japanese animation, dubbed into English](https://img.youtube.com/vi/qXosYS-cTXk/maxresdefault.jpg)](https://www.youtube.com/watch?v=qXosYS-cTXk) | [![Japanese live action, dubbed into English](https://img.youtube.com/vi/2DsFAoTbQ8E/maxresdefault.jpg)](https://www.youtube.com/watch?v=2DsFAoTbQ8E) |

[Watch more examples in the YouTube playlist](https://www.youtube.com/playlist?list=PLeA4J2LS840I).

## Getting started

1. **Install/Open a desktop AI app**, such as ChatGPT, Claude or OpenCode,
   with access to your local files and a terminal. You can enable remote control if
   you want to monitor the dubbing process when you're away from your computer.
2. **Ask it to dub your video.** Give it this repository, your video's
   path and the language you want. For example:

   > Use https://github.com/swax/dub-anything to dub D:\videos\my-video.mkv
   > into English. Download the repository and install the prerequisites for me.

3. **Let the agent handle the rest.** It reads the project instructions,
   installs the tools, VoiceStudio and models, then directs, renders and checks
   the dub. It may ask you to sign in or accept a model license;
   after that, it's mostly hands off. The first run includes large downloads,
   and a long video can take hours.
4. **Watch the result.** You get the dubbed file and a short list of moments to
   check, with timestamps. If anything needs fixing, just ask the AI: tell it
   what went wrong and where, and it re-renders the affected parts.

Each actor keeps their native accent by default, using a faster engine with
more accurate voice cloning. You can specify a different accent in your request,
such as American English for an English dub.

## What you need

Choose a computer for local processing.

- **macOS** (Apple Silicon or Intel)
- **Windows with an NVIDIA GPU** (6 GB or more)
- **Windows with an AMD Radeon GPU** (RDNA 3 or newer, Ryzen AI)
- **Linux with an NVIDIA GPU** (6 GB or more). Linux AMD is untested.

No suitable GPU? Your agent can rent one by the hour and run the dub there: a
half-hour episode cost under a dollar ([cloud guide](docs/cloud/README.md)).

Choose an AI coding agent and a plan to run it.

- **Claude** Pro or Max, with Claude Code or the Claude desktop app
- **ChatGPT** Plus or Pro, with Codex
- **OpenCode** with an API key, or a local model that can read images

**Disk space:** about 40 GB, plus room to work (a long video in both voices
used about 85 GB until it was cleaned up).

Your agent installs our [VoiceStudio fork](https://github.com/swax/VoiceStudio),
pinned as `vendor/VoiceStudio`, and the other prerequisites as part of the first
run. [Setup](docs/setup/README.md#3-voicestudio-pinned-fork) initializes the submodule
automatically.

## What the agent checks

- **An agent directs, line by line.** It works out who says each line from
  voice matching, video frames and the dialogue, fixes what speech recognition
  misheard, writes a translation timed to the actor, and triages every QA flag.
  It tells you which lines are guesses instead of hiding them.
- **Each line follows the original.** When the reference is usable and the pair supports it, the clone hears
  the actor's own delivery of that very line, so a shout stays a shout and a
  murmur stays a murmur.
- **Each line takes the actor's time.** Every take is re-timed to end where the
  actor stops, so turns land where they did in the original, without dead air.
  Each line's length is predicted before rendering, so the translation is
  written to fill the time.
- **Every line is checked.** Each rendered line is transcribed back. A garbled
  one gets fresh takes, up to three rounds, and the best take is kept.
- **It reads the picture.** Burned-in captions become the transcript (and often
  name the speaker), and text on screen, like title cards and signs, can be
  translated as subtitles placed beside it.
- **The rest stays original.** Between lines you hear the original soundtrack,
  so songs, laughs and names stay the actor's own.
- **Chosen by ear.** The defaults were picked by listening to the alternatives
  side by side. What was measured is in [the research notes](docs/research/README.md).

## How long it takes

A short clip takes minutes. A 90-minute video with the actors' native accents
took 4.1 hours of machine time on a laptop RTX 4090, nearly all of it on the
GPU: about half preparing the parts and two fifths rendering and checking the
voices. Adding an optional American English audio track brings the total to
about seven hours. The agent directs while the renders run, and on a long
video it can split the directing across helper agents.

See [runtime and usage estimates](docs/README.md#runtime-and-usage) for
other GPUs, subtitles, agent usage limits and resuming a job.

## Privacy

Local jobs process audio and video on your computer. The directing AI provider
may receive transcripts, frames and review audio. Fully offline direction needs
a local model and previously installed tools and weights. On a [rented GPU](docs/cloud/README.md),
the host can access the uploaded film, voice samples and job files until teardown.

## Responsible use

Only dub media you have the rights to, and only clone voices with the consent
the use requires. A dub made from someone else's video or voice is for private
use unless you have permission.

## Documentation

Start with [the documentation index](docs/README.md) for setup, the pipeline
diagram, the [directing workflow](docs/directing/README.md) and the
[manual walkthrough](docs/directing/manual.md). To request a language pair
that isn't listed yet, see [adding a language](docs/languages/README.md#adding-a-language).

## Contributing

Bug reports, ideas and pull requests are welcome, new languages most of all.
If your AI fixes a bug, improves the workflow or adds a language, you can ask it
to send the changes back as a pull request. Sharing is optional.
[The directing guide](docs/directing/README.md) explains how the pieces fit. Python is
formatted and linted with ruff (`uvx ruff format`, `uvx ruff check`), and
the [agent setup guide](docs/setup/README.md) shows how to turn on the pre-commit check.
The tests need no GPU ([the contributor guide](scripts/README.md) says how to run
them), and CI runs ruff and the tests on every push and pull request.

`videos/` and `work/` are git-ignored so that source media, transcripts and
voice references stay out of the repository. Don't force-add them, and use
invented examples in docs and commit messages.

## Built on

Dub Anything is direction and glue around excellent open-source work:

- [VoiceStudio](https://github.com/debpalash/VoiceStudio): the voice backend
  (dubbing jobs, cloning, mixing)
- [OmniVoice](https://github.com/k2-fsa/OmniVoice): the actor's-voice clones
- [IndexTTS](https://github.com/index-tts/index-tts): native English for the
  American voice
- [Chatterbox](https://github.com/resemble-ai/chatterbox): voice conversion to
  each actor's timbre
- [Whisper](https://github.com/openai/whisper), through
  [faster-whisper](https://github.com/SYSTRAN/faster-whisper): transcription
- [pyannote](https://github.com/pyannote/pyannote-audio) and
  [WeSpeaker](https://github.com/wenet-e2e/wespeaker): who speaks when, and
  voice matching
- [Silero VAD](https://github.com/snakers4/silero-vad): where speech really
  starts and stops
- Mel-Band Roformer, through
  [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator):
  voices apart from the music
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx): the second-opinion
  recognisers
- [RapidOCR](https://github.com/RapidAI/RapidOCR) with
  [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)'s PP-OCRv5: reading
  captions and signs
- [FFmpeg](https://ffmpeg.org): cutting, mixing and muxing

## License

Dub Anything's own code is MIT-licensed ([LICENSE](LICENSE)). It talks to
VoiceStudio over HTTP. The pinned VoiceStudio fork in `vendor/VoiceStudio`
retains its AGPL-3.0 license, including our backend changes; see its
[license and notices](https://github.com/swax/VoiceStudio/blob/main/LICENSE-NOTICE.md). The
models have their own licenses: pyannote is gated on Hugging Face, the
Sortformer weights are CC-BY-NC, and Chatterbox is MIT. Check each one before
any commercial use.
