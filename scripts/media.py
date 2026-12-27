"""Split, inspect, preview and package video and subtitles."""

from dubbing.cli import dispatch

COMMANDS = {
    "split": ("media.split", "Split a source video at pauses in speech."),
    "cuts": ("media.cuts", "Inspect proposed cuts against the dialogue."),
    "frames": ("media.frames", "Make a labeled grid of video frames."),
    "subs": ("subtitles.subs", "Read captions and subtitles from the picture."),
    "signs": ("subtitles.signs", "Find, preview or update on-screen text."),
    "clip": ("media.review_clip", "Extract a scene with one or two audio tracks."),
    "preview": ("media.preview", "Build or serve a switchable review player."),
    "assemble": ("media.assemble", "Join parts and produce subtitle files."),
    "deliver": ("media.deliver", "Package and verify the working copy."),
    "mend": ("media.mend", "Mend the joins between parts in a film delivered before."),
}

if __name__ == "__main__":
    raise SystemExit(dispatch(__doc__, COMMANDS))
