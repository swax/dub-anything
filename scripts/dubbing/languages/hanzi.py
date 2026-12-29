"""What the languages written in Chinese characters, without spaces, share (ja.py, yue.py,
zh.py), and how Chinese writes numbers in them (yue.py)."""

import difflib
import re
import unicodedata

MATCH = 0.8  # characters are finer than words: one misheard in a short line costs more
STOPS = "、。，！？；：!?…）】」』"


def two_lines(text):
    """A subtitle cue's text. There are no spaces to wrap at, so a long line is broken in
    two at the punctuation (else the character) nearest its middle."""
    if len(text) <= 22 or "\n" in text:
        return text
    mid = len(text) / 2
    breaks = [i + 1 for i, c in enumerate(text[:-1]) if c in STOPS + " \u3000" and text[i + 1] not in STOPS]
    cut = min(breaks, key=lambda i: abs(i - mid)) if breaks else round(mid)
    if abs(cut - mid) > len(text) / 4:
        cut = round(mid)
    return text[:cut].rstrip() + "\n" + text[cut:].lstrip()


def compare_characters(want, got, written, negation):
    """Check a take for qa.py lines, character by character: (notes, similarity). want and
    got are the line and the transcript as they are said, `written` the two texts to count
    the forms of `negation` in. Notes: leading junk, the match, a flipped negation."""
    notes = []
    k = got.find(want[:3]) if len(want) >= 3 else -1
    if 1 < k <= 8:
        notes.append(f"leading extra: '{got[:k]}'")
    ratio = difflib.SequenceMatcher(None, want, got).ratio()
    if not got:
        notes.append("silent or unintelligible")
    elif ratio < MATCH:
        notes.append(f"match {ratio:.2f}")
    negations = [len(negation.findall(text)) for text in written]
    if got and negations[0] != negations[1]:
        notes.append("negation differs")
    return notes, ratio


DIGITS = str.maketrans("零〇一二兩两三四五六七八九", "0012223456789")
NUMBER = re.compile(
    r"[-負负]?[\d零〇一二兩两三四五六七八九十百千萬万億亿廿卅卌]+(?:[.點点][\d零〇一二兩两三四五六七八九]+)?"
)
PLACES = {"十": 10, "百": 100, "千": 1000, "萬": 10000, "万": 10000, "億": 100000000, "亿": 100000000}


def normalize_numbers(text):
    """Canonicalize digit sequences, decimal and place-value numerals for QA.
    Colloquial implied units and idioms still need the listener's judgement.
    """
    numbers = []

    def replace(match):
        token = match.group().replace("廿", "二十").replace("卅", "三十").replace("卌", "四十")
        sign = "-" if token[0] in "-負负" else ""
        token = token.lstrip("-負负").translate(DIGITS).replace("點", ".").replace("点", ".")
        whole, dot, fraction = token.partition(".")
        if any(c in PLACES for c in whole):
            total, section, current = 0, 0, 0
            for c in whole:
                if c.isdecimal():
                    current = current * 10 + int(c)
                else:
                    place = PLACES[c]
                    if place < 10000:
                        section += (current or 1) * place
                    elif place == 10000:
                        total += (section + current) * place
                        section = 0
                    else:
                        total = (total + section + current) * place
                        section = 0
                    current = 0
            whole = str(total + section + current)
        fraction = fraction.rstrip("0")
        value = sign + whole + ("." + fraction if dot and fraction else "")
        numbers.append(value)
        return value

    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)
    return NUMBER.sub(replace, text), numbers
