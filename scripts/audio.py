"""Prepare dialogue and inspect speech timing and sound."""

from dubbing.cli import dispatch

COMMANDS = {
    "separate": ("audio.separate", "Isolate dialogue and background audio."),
    "draft": ("audio.draft", "Build a timed transcript and suggest speakers."),
    "second": ("audio.second", "Compare the draft with two more recognizers."),
    "words": ("audio.asr_words", "Recheck selected passages with word timings."),
    "edges": ("audio.edges", "Find or adjust windows that cut off speech."),
    "tails": ("audio.tails", "Measure how long voices ring out."),
    "ambience": ("audio.ambience", "Compare a background repair with the original."),
    "room": ("audio.room_tone", "List the windows whose background has lost the sound of the room."),
    "onsets": ("audio.onsets", "Locate the start of a sound."),
    "energy": ("audio.energy", "Chart vocal levels over time."),
    "pitch": ("audio.pitch", "Measure pitch in a passage."),
    "contour": ("audio.contour", "Show how pitch changes over time."),
    "convert": ("rendering.vc", "Convert rendered takes to an actor's timbre."),
}

if __name__ == "__main__":
    raise SystemExit(dispatch(__doc__, COMMANDS))
