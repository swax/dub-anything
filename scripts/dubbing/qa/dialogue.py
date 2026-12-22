"""Compare expected and recognized dialogue and identify changes that need human review."""

import difflib
import re

from dubbing.languages import LANGUAGES


def normalized(text, lang):
    """Expose normalized tokens, in addition to preserving the raw hearing."""
    module = LANGUAGES[lang]
    return module.words(text) if hasattr(module, "words") else module.units(text)


def comparison(want, got, lang):
    """Keep normal QA reasons and alignment differences as separate evidence."""
    notes, ratio = LANGUAGES[lang].compare(want, got)
    reading_modes = None
    if lang in ("en", "es"):
        split = LANGUAGES[lang].words
        a, b, expected, heard = max(
            (
                (a, b, split(want, a), split(got, b))
                for a in ("plain", "pairs", "digits")
                for b in ("plain", "pairs", "digits")
            ),
            key=lambda row: difflib.SequenceMatcher(None, row[2], row[3]).ratio(),
        )
        reading_modes = {"expected": a, "heard": b}
    else:
        expected, heard = normalized(want, lang), normalized(got, lang)
    changes = [
        {"operation": tag, "expected": expected[a:b], "heard": heard[c:d]}
        for tag, a, b, c, d in difflib.SequenceMatcher(None, expected, heard).get_opcodes()
        if tag != "equal"
    ]
    name_changes = []
    if lang == "en":
        names = {
            token
            for match in re.finditer(r"\b[A-Z][a-z]+\b", want)
            if match.start() and want[: match.start()].rstrip()[-1:] not in (".", "!", "?")
            for token in normalized(match.group(), lang)
        }
        for change in changes:
            name_changes += sorted(names.intersection(change["expected"]) - set(change["heard"]))
    return {
        "notes": list(notes),
        "ratio": ratio,
        "expected": expected,
        "heard": heard,
        "changes": changes,
        "name_like_changes": name_changes,
        "reading_modes": reading_modes,
    }


def semantic_risks(comp, lang="en"):
    """Keep local omissions and meaning-bearing substitutions visible at high match.

    These are review prompts, never automatic diagnoses. A second recognizer
    agreeing with the intended text cannot dismiss a primary semantic risk.
    """
    risks = [
        n
        for n in comp["notes"]
        if "number" in n or "negation" in n or n.startswith(("leading extra:", "trailing extra:"))
    ]
    if comp.get("name_like_changes"):
        risks.append("possible name disagreement")
    for change in comp["changes"]:
        if change["operation"] == "delete":
            risks.append("possible omitted words or clause")
        if lang == "en":
            left, right = set(change["expected"]), set(change["heard"])
            if (left | right) & {"mother", "father", "sister", "brother", "husband", "wife", "he", "she", "his", "her"}:
                risks.append("possible relationship or pronoun change")
            if {word.rstrip("s") for word in left | right} & {
                "centimeter",
                "millimeter",
                "meter",
                "kilometer",
                "kilogram",
                "gram",
                "mile",
                "percent",
                "hour",
                "minute",
                "second",
            }:
                risks.append("possible unit change")
    return sorted(set(risks))
