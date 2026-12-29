"""French: a source for dubs into English (docs/languages/fr.md)."""

import re
import unicodedata

from .latin import two_lines

NAME, ISO3, NATIVE = "French", "fra", "Français"

# ---- heard: the source ----

# Whisper's stock hallucinations on hums, music and silence, told the speech is French.
# The words around an apostrophe are left out ("merci d'avoir regardé"): it writes either kind.
HALLUCINATIONS = (
    "sous-titres réalisés",
    "sous-titres par",
    "sous-titrage",
    "amara.org",
    "avoir regardé cette vidéo",
    "oubliez pas de vous abonner",
    "abonnez-vous",
    "à la prochaine vidéo",
)
# Whole phrases it writes on a breath, a laugh or crowd noise. Real thanks and goodbyes are
# common in dialogue, so only a recovered phrase that says nothing else is suspect.
THANKS = ("merci", "merci beaucoup", "au revoir")
SECOND_OPINIONS = {
    "parakeet": "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
    "canary": "csukuangfj/sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8",
}
# The reader of captions and signs: PP-OCRv5's Latin recogniser, which knows the accents.
OCR = ("PPOCRV5", "LATIN", "MOBILE")


def plain(text):
    """Lowercase, without accents (capitals often lose them: "MUSEE FERME") and with the
    ligatures as two letters: Whisper writes "cœur" where another model writes "coeur"."""
    text = text.lower().replace("œ", "oe").replace("æ", "ae")
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def units(text):
    """What audio.py second compares two transcripts by: words, split at the apostrophe
    too. An elided word is a word of its own ("l'homme", "j'ai"), so a recogniser that
    misses it differs by that word and not by the noun or verb after it."""
    return re.findall(r"[a-z0-9]+", plain(text))


# ---- spoken: the dub (nothing dubs into French yet) ----

VOICES = ("actor",)
JOIN = " "  # between Whisper's segments of a take


def speakable(text):
    """A line's text as the voice engine gets it: a number without the space or point
    French groups its thousands with ("150 000"), as en.py drops the comma."""
    return re.sub(r"(?<=\d)[ .\u00a0\u202f](?=\d{3}\b)", "", text)


# ---- written: track names and subtitles ----


def subtitle(text):
    """A subtitle cue's text, broken in two when it's long (latin.two_lines). French puts
    a space before "?", "!", ":" and ";" and inside its quotation marks: made unbreakable,
    so that neither the break nor a player leaves the mark on a line of its own."""
    text = re.sub(r" (?=[?!:;»])", "\u00a0", text)
    return two_lines(re.sub(r"(?<=«) ", "\u00a0", text))


TITLES = {
    "dub": {"actor": "Doublage français (voix de l'acteur)"},
    "subs": {"actor": "Français (doublage avec la voix de l'acteur)"},
    "signs": "Français (textes à l'écran uniquement)",
    "subtitles": "Français (sous-titres)",
    "transcript": "Français (transcription)",
    "original": "Français (original)",
}
FONT = "Arial"  # has the accents, œ, « and »
READING_CPS = 17  # letters a second a subtitle can be read at in comfort (spaces count)
