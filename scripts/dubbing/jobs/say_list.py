"""A job's say.txt: words its voices would misread, and how to spell them for the voice.

    # as written | as the voice should get it
    Anneke | Ah-neh-keh
    Miné | Mee-neh

It sits beside the job's cast.txt. dub.py write gives every line with such a word a "say",
which only the voice gets: subtitles, QA and the take's ID keep the text as written. A
word counts whole and as it is capitalised, so an accent can tell a name from an English
word ("Miné" from "Mine's better"). A line's own say= field goes before the list.
"""

import re
import unicodedata

FILE = "say.txt"


def read(text):
    """{as written: as said} from the file's rows (None: no file). ValueError names a bad row."""
    found = {}
    for number, raw in enumerate((text or "").splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith("#"):
            continue
        written, _, said = (column.strip() for column in row.partition("|"))
        if not written or not said or "|" in said:
            raise ValueError(f"{FILE} row {number}: expected `as written | as said`: {row}")
        found[unicodedata.normalize("NFC", written)] = said
    return found


def respelled(text, say):
    """A line's words with the listed ones spelled as they are said."""
    text = unicodedata.normalize("NFC", text)
    if not say:
        return text
    words = "|".join(re.escape(word) for word in sorted(say, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{words})(?!\w)", lambda found: say[found.group()], text)


def used(text, say):
    """The listed words a text has, with how each is said."""
    text = unicodedata.normalize("NFC", text)
    return {word: said for word, said in say.items() if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text)}
