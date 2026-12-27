"""What the languages written in Latin letters, with spaces between words, share
(en.py, es.py, fr.py)."""

import difflib
import re
import unicodedata

MATCH = 0.85  # a take's words against its line's, below which QA flags it
RUDE_WORD = "rude word"  # how the note begins on one the line doesn't have


def word_units(text):
    """What audio.py second compares two transcripts by: lowercase words, without their
    accents (Whisper writes "esta" where another model writes "está") and apostrophes."""
    text = unicodedata.normalize("NFD", text.lower().replace("'", "").replace("’", ""))
    return re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))


LINE = 42  # a subtitle line's usual limit, in letters (a full-width character counts two)


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def two_lines(text):
    """A subtitle cue's text, broken in two when it's longer than a LINE: at the
    space that keeps the halves most even, one after punctuation if it's nearly
    as even, and not after a short word (an article, a preposition, "I"), which
    belongs with the words after it. Players wrap a long line by themselves, but
    some never do and others leave one word on its own line. Breaks written in
    the text stay."""
    if "\n" in text or width(text) <= LINE:
        return text
    spaces = [i for i, c in enumerate(text) if c == " "]
    if not spaces:
        return text

    def odds(i):
        before = text[:i].rsplit(" ", 1)[-1]
        word = before.rstrip(".")
        # A short word goes with what follows ("a", "to", "I"), and so does a short
        # capitalized abbreviation ("No.", "Mr."), whose period ends no sentence.
        short = word.isalpha() and len(word) <= 3 and (before == word or word[0].isupper())
        return (
            abs(width(text[:i]) - width(text[i + 1 :]))
            - (6 if before[-1] in ",.;:!?…—" and not short else 0)
            + (6 if short else 0)
        )

    cut = min(spaces, key=odds)
    return text[:cut] + "\n" + text[cut + 1 :]


def as_written(want_w, got_w, homophones):
    """`got_w` with each word that only sounds like the script's in its place ("you too"
    for "you two") written as the script has it. `homophones` gives such words one value."""
    out = list(got_w)
    for op, a, b, c, d in difflib.SequenceMatcher(None, want_w, got_w).get_opcodes():
        if op == "replace" and b - a == d - c:
            for want, k in zip(want_w[a:b], range(c, d), strict=True):
                if want in homophones and homophones[want] == homophones.get(got_w[k]):
                    out[k] = want
    return out


def compare_words(want, got, split, readings, negations, is_number, homophones=None, rude=()):
    """Check a take for qa.py lines, word by word: (notes, similarity). split(text,
    reading) gives a text's normalized words with its numbers spelled out in that
    reading, and each side is read in whichever of `readings` matches best ("1979"
    is "nineteen seventy nine", "03" "zero three"). Notes: extra words at either end, the better
    of word- or letter-level match, a changed count of `negations`, a number
    (a word is_number says one) heard as another, and a word of `rude` that the
    script doesn't have. `homophones` as in as_written."""
    want_w, got_w = max(
        ((split(want, a), split(got, b)) for a in readings for b in readings),
        key=lambda pair: difflib.SequenceMatcher(None, *pair).ratio(),
    )
    got_w = as_written(want_w, got_w, homophones or {})
    notes = []
    if want_w and want_w[0] in got_w[:4] and got_w.index(want_w[0]) > 0:
        notes.append(f"leading extra: '{' '.join(got_w[: got_w.index(want_w[0])])}'")
    # A stray syllable after an otherwise exact line can still score above MATCH.
    # Require the complete normalized prefix, so a repeated final word inside
    # the sentence or a spelling change alone cannot look like a trailing word.
    if want_w and len(got_w) > len(want_w) and got_w[: len(want_w)] == want_w:
        notes.append(f"trailing extra: '{' '.join(got_w[len(want_w) :])}'")
    ratio = max(
        difflib.SequenceMatcher(None, want_w, got_w).ratio(),
        difflib.SequenceMatcher(None, "".join(want_w), "".join(got_w)).ratio(),
    )
    if not got_w:
        notes.append("silent or unintelligible")
    elif ratio < MATCH:
        notes.append(f"match {ratio:.2f}")
    # A close match can still flip the meaning ("can" heard as "can't", "seventy" as "forty").
    if got_w and sum(w in negations for w in want_w) != sum(w in negations for w in got_w):
        notes.append("negation differs")
    nums = lambda ws: [w for w in ws if is_number(w)]  # noqa: E731
    if got_w and nums(want_w) != nums(got_w):
        notes.append(f"number differs: '{' '.join(nums(want_w))}' -> '{' '.join(nums(got_w))}'")
    # One vowel can turn a harmless word into a rude one, and the rest of the line still matches.
    if slips := [w for w in got_w if w in rude and w not in want_w]:
        notes.append(f"{RUDE_WORD}: '{' '.join(slips)}'")
    return notes, ratio
