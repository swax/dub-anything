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


def new_render(pair):
    """The render settings a new part in the actor's voice starts from (docs/directing/render.md)."""
    return {
        "line_ref": PAIRS[pair]["line_ref"],
        "ref_prefix": False,
        "fill": True,
        "dips": True,
        "cast_lines": True,
        "predict_speed": True,
    }


# What a "render" block without these later settings stands for on a part already rendered,
# whose takes stay, and in the American voice.
EARLIER = {"ref_prefix": True, "cast_lines": False, "predict_speed": False}


def complete_render(mode, pair, rendered):
    """A script's "render" block with new_render's value for each setting it leaves out, but
    for the EARLIER ones that keep their old meaning: writing those into a rendered part's
    script would change its fingerprint and render it again."""
    kept = EARLIER if mode and (rendered or mode.get("voice") == "american") else ()
    return {"voice": "actor", **{k: v for k, v in new_render(pair).items() if k not in kept}, **(mode or {})}


def write_render(work, pair):
    """Complete the render settings in a part's script.json, so that a later default doesn't
    change them: in the file as it is now, which the director may have saved again since it
    was read."""
    rendered = load_json(work / "rendered.json")

    def complete(script):
        if not script or not script.get("lines"):
            return None
        mode = complete_render(script.get("render"), pair, rendered)
        return None if mode == script.get("render") else {**script, "render": mode}

    update_json(work / "script.json", complete)


def render_mode(work, script, args, pair=PAIR):
    """How a part is rendered: its script's "render" block, completed (and written, so later
    runs agree). The --[no-]line-ref, --[no-]fill, --[no-]predict-speed and --voice flags
    override it for one run."""
    mode = {**EARLIER, **complete_render(script.get("render"), pair, load_json(work / "rendered.json"))}
    write_render(work, pair)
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
