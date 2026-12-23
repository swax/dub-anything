"""Validate instructions and resolve the voice and render options of a directed part."""

from dubbing.core import load_json, update_json
from dubbing.languages import LANGUAGES, NAMES, PAIR, PAIRS

# OmniVoice only accepts these instruct tags (omnivoice/utils/voice_design.py);
# anything else, including VoiceStudio's free-text `direction`, aborts the dub.
INSTRUCT_TAGS = {
    "male",
    "female",
    "child",
    "teenager",
    "young adult",
    "middle-aged",
    "elderly",
    "very low pitch",
    "low pitch",
    "moderate pitch",
    "high pitch",
    "very high pitch",
    "whisper",
    *(
        f"{a} accent"
        for a in (
            "american",
            "british",
            "australian",
            "chinese",
            "canadian",
            "indian",
            "korean",
            "portuguese",
            "russian",
            "japanese",
        )
    ),
}
EFFECTS = ["broadcast", "cinematic", "podcast", "warm", "bright", "raw", "echo", "pa", "telephone"]


def check_instruct(line):
    tags = [t.strip() for t in line.get("instruct", "").split(",") if t.strip()]
    bad = [t for t in tags if t not in INSTRUCT_TAGS]
    if bad:
        raise SystemExit(f"line {line['start']}: unsupported instruct {bad}; allowed: {sorted(INSTRUCT_TAGS)}")
    return ", ".join(tags)


# The render's "voice": "actor" (OmniVoice clones the actor, accent and all) or "american"
# (IndexTTS speaks native English, following each line's original delivery, and audio.py convert
# then gives every take the actor's timbre). Which a dub into a language can have is
# its module's VOICES (languages/): the American voice is English only.
VOICES = ("actor", "american")


def render_mode(work, script, args, pair=PAIR):
    """How a part is rendered: script.json's "render" block, {"line_ref": .., "fill": ..,
    "dips": .., "cast_lines": .., "predict_speed": .., "voice": "actor" | "american"}. A
    part without one gets the defaults (per-line references, fill, references cut at
    a dip when speech runs on past a window, and the window check's voice test against
    the characters' cast lines too: references.unclean_windows) if it has never been
    rendered (per-line references only where languages.PAIRS says so for the
    part's pair), and the earlier behaviour (all off) if it has, so approved
    takes don't change under a new default; the block is then written so later runs
    agree. The --[no-]line-ref, --[no-]fill, --[no-]predict-speed and --voice flags
    override it for one run."""
    mode = script.get("render")
    fresh = not load_json(work / "rendered.json")
    if mode is None or "dips" not in mode or ("cast_lines" not in mode and fresh):
        # "dips" and "cast_lines" came after the others: a part rendered without them keeps its
        # takes. A rendered part's block isn't rewritten for "cast_lines" (missing reads as off),
        # so its script, and dub_anything.py's record of it, stay as they were.
        mode = script["render"] = {
            "line_ref": fresh and PAIRS[pair]["line_ref"],
            "fill": fresh,
            "dips": fresh,
            **(mode or {}),
        }
        if fresh:
            mode.setdefault("cast_lines", True)
        # Into the file as it is now: the director may have saved it again since it was read.
        update_json(work / "script.json", lambda current: current and {**current, "render": mode})
        print(
            f"  render mode written to script.json: {mode}"
            + ("" if fresh else " (this part was rendered before some of these became the default)")
        )
    mode = {
        "line_ref": False,
        "fill": False,
        "predict_speed": False,
        "voice": "actor",
        "dips": False,
        "cast_lines": False,
        **mode,
    }
    for key in ("line_ref", "fill", "predict_speed", "voice"):
        if getattr(args, key) is not None:
            mode[key] = getattr(args, key)
    if mode["voice"] not in VOICES:
        raise SystemExit(f"render voice {mode['voice']!r}: use one of {VOICES}")
    if mode["voice"] not in LANGUAGES[pair[1]].VOICES:
        raise SystemExit(
            f"the {mode['voice']} voice doesn't dub into {NAMES[pair[1]]}, which this part is dubbed "
            f"into (it has: {', '.join(LANGUAGES[pair[1]].VOICES)})"
        )
    if mode["voice"] == "american" and mode["line_ref"]:
        # IndexTTS takes the actor's delivery from its emotion reference instead.
        mode["line_ref"] = False
    return mode
