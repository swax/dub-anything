"""What makes a directed script ready, and the script each voice renders.

Shared by qa.py check and the job runner. These checks do not load speech models,
run the backend, or mutate the input. Only mark_ready writes a script.
"""

from dubbing import core
from dubbing.audio import ambience, voice_free
from dubbing.casting.references import fallback_voice
from dubbing.casting.voicecast import line_id
from dubbing.languages import LANGUAGES
from dubbing.rendering.lengths import FILL_SPEED
from dubbing.rendering.options import EFFECTS
from dubbing.subtitles import ass

AMERICAN_RENDER = {"line_ref": False, "fill": True, "dips": False, "cast_lines": False, "voice": "american"}
ACTOR_RENDER = {"line_ref": True, "fill": True, "dips": True, "cast_lines": True, "voice": "actor"}

# Every field a script may have (docs/reference/script-format.md), those of its lists by list.
# render.ambience and voice_free check their own.
COMMON = {"start", "end", *core.REMARKS}
SAID = COMMON | {"voice", "text", "subtitle", *LANGUAGES}
FIELDS = {
    "lines": SAID
    | {"take", "line_ref", "fallback_voice", "ref_prefix", "actor_end", "speed", "text_us", "instruct"}
    | {"effect", "attenuate_db", "say", "emo_alpha"},
    "captions": SAID,
    "signs": COMMON | {"text", "box", "place", "box_end", "seen", "size", "width", "boxed", *LANGUAGES},
    "subtitle_layout": COMMON | {"top", "left", "right"},
}
SCRIPT = {*FIELDS, "voice_free", "room_tone", "render", "ready", "rows", *core.REMARKS}
RENDER = {*AMERICAN_RENDER, "ref_prefix", "predict_speed", "fallback_voices", "ambience", *core.REMARKS}


def unknown_fields(script):
    """The fields nothing reads, a misspelt one among them, with where they stand."""
    found = [key for key in script if key not in SCRIPT]
    if isinstance(script.get("render"), dict):
        found += [f"render.{key}" for key in script["render"] if key not in RENDER]
    for name, known in FIELDS.items():
        entries = script.get(name) if isinstance(script.get(name), list) else []
        for i, entry in enumerate(entries):
            found += [f"{name}[{i}].{key}" for key in entry if key not in known] if isinstance(entry, dict) else []
    return [f"unknown field {field}" for field in found]


def subtitles_only(job):
    """A job with no voices subtitles its video: nothing is cloned or rendered."""
    return not job["voices"]


def derived_script(script, voice):
    """The script a voice renders from: the director's, with "text_us" for the American voice."""
    if voice == "actor":
        return script
    s = {k: v for k, v in script.items() if k not in ("ready", "render")}
    s["lines"] = []
    for line in script["lines"]:
        spoken = dict(line)
        if "text_us" in spoken:
            # The American voice may say something entirely different.
            spoken["text"] = spoken.pop("text_us")
            spoken.pop("subtitle", None)
            spoken.pop("say", None)
        s["lines"].append(spoken)
    s["render"] = dict(AMERICAN_RENDER)
    if "ambience" in script.get("render", {}):
        s["render"]["ambience"] = script["render"]["ambience"]
    return s


def render_problems(script, voices):
    """Validate the part-wide options before checking individual voice overrides."""
    mode = script.get("render", {})
    if not isinstance(mode, dict):
        return ["render must be an object"]
    problems = []
    if "ref_prefix" in mode and not isinstance(mode["ref_prefix"], bool):
        problems.append("render.ref_prefix must be true or false")
    if "ambience" in mode:
        try:
            ambience.validate(mode["ambience"])
            if mode["ambience"] and (voices is None or not script.get("lines")):
                problems.append("render.ambience needs spoken dub lines")
        except ValueError as error:
            problems.append(str(error))
    mapping = mode.get("fallback_voices", {})
    if not isinstance(mapping, dict):
        return problems + ["render.fallback_voices must be an object"]
    for key, selected in mapping.items():
        if not isinstance(key, str) or not isinstance(selected, str) or not selected.strip():
            problems.append("render.fallback_voices must map voice keys to nonblank voice keys")
        elif voices is not None:
            try:
                if key not in voices:
                    raise ValueError("source voice is absent from voices.json")
                fallback_voice({"voice": key}, mode, voices)
            except ValueError as error:
                problems.append(f"render.fallback_voices[{key}]: {error}")
    return problems


def cue_problems(line, label, *, caption, mode, voices, american):
    """Captions share the timing and display fields but never request a take."""
    if not isinstance(line, dict):
        return [f"{label} must be an object"]
    problems = ass.span_problems(line, label)
    if not caption:
        if "actor_end" in line:
            if not ass.finite(line["actor_end"]) or (
                not problems and not line["start"] < line["actor_end"] <= line["end"]
            ):
                problems.append(f"{label}.actor_end must be a finite time inside the line's window")
        if "ref_prefix" in line and not isinstance(line["ref_prefix"], bool):
            problems.append(f"{label}.ref_prefix must be true or false")
        if line.get("effect", EFFECTS[0]) not in EFFECTS:
            problems.append(f"{label}.effect must be one of {', '.join(EFFECTS)}")
        if not ass.finite(line.get("take", 1)):
            problems.append(f"{label}.take must be a number")
        if not ass.finite(line.get("attenuate_db", 0)) or line.get("attenuate_db", 0) < 0:
            problems.append(f"{label}.attenuate_db must be a number of decibels, 0 or more")
        if "speed" in line and (not ass.finite(line["speed"]) or not FILL_SPEED[0] <= line["speed"] <= FILL_SPEED[1]):
            problems.append(f"{label}.speed must be finite and between {FILL_SPEED[0]} and {FILL_SPEED[1]}")
    if not isinstance(line.get("text"), str):
        problems.append(f"{label}.text must be text")
    elif not caption and not line["text"].strip():
        problems.append(f"{label}.text must be nonblank text")
    for field in ("subtitle", "say"):
        if field in line and (not isinstance(line[field], str) or not line[field].strip()):
            problems.append(f"{label}.{field} must be nonblank text")
    if caption or voices is None:
        return problems
    voice = line.get("voice")
    if not isinstance(voice, str) or voice not in voices:
        problems.append(f"{label}.voice must name a key in voices.json")
    elif "fallback_voice" in line:
        try:
            fallback_voice(line, mode, voices)
        except ValueError as error:
            problems.append(f"{label}.fallback_voice: {error}")
    if american and "text_us" in line and (not isinstance(line["text_us"], str) or not line["text_us"].strip()):
        problems.append(f"{label}.text_us must be nonblank text")
    return problems


def ready_problems(script, voices=None, american=False, actor=True):
    """Clear structural failures before a ready mark can queue a render.

    None for voices means subtitles only. Overlap and cue order are directing
    choices. Each spoken occurrence needs its own ID in the backend request.
    """
    if not isinstance(script, dict):
        return ["script must be an object"]

    problems = unknown_fields(script) + render_problems(script, voices)
    mode = script.get("render")
    for field in ("lines", "captions"):
        if field == "captions" and field not in script:
            continue
        entries = script.get(field)
        if not isinstance(entries, list):
            problems.append(f"{field} must be a list")
            continue
        for i, line in enumerate(entries):
            problems += cue_problems(
                line,
                f"{field}[{i}]",
                caption=field == "captions",
                mode=mode if isinstance(mode, dict) else {},
                voices=voices,
                american=american,
            )
    if "subtitle_layout" in script:
        problems += ass.layout_problems(script["subtitle_layout"])
    if "signs" in script:
        problems += ass.sign_problems(script["signs"])
    if script.get("room_tone", []) != []:
        problems.append("room_tone can only be [], which turns the repair off: carry a sound on with render.ambience")
    if "voice_free" in script and not problems:
        problems += voice_free.problems(script)
    if not problems and voices is not None:
        for variant, enabled in (("actor", actor), ("american", american)):
            if not enabled:
                continue
            seen = {}
            for i, line in enumerate(derived_script(script, variant)["lines"]):
                lid = line_id(line, voices)
                if lid in seen:
                    problems.append(
                        f"{variant} lines[{i}] shares a take ID with lines[{seen[lid]}]; give the repeat a distinct take number"
                    )
                else:
                    seen[lid] = i
    return problems


def mark_ready(name, checked):
    """Set a part's ready mark on the script that was checked: if the file was saved
    again since, what it holds now wasn't checked, and it is left without the mark."""

    def mark(current):
        if current != checked:
            raise SystemExit(f"{name}: script.json changed while it was checked: not marked ready, check it again")
        return None if current.get("ready") else {**current, "ready": True}

    core.update_json(core.part_dir(name) / "script.json", mark)
