"""Chinese: a source for English dubs, checked on Mandarin (docs/languages/zh.md).
Compare transcripts by characters: recognisers don't agree on word spacing.
Simplified and traditional spellings are kept as written, not transliterated.
"""

import unicodedata

NAME, ISO3, NATIVE = "Chinese", "zho", "中文"

# ---- heard: the source ----

# Stock credits and channel calls on music/silence. Real thanks are common, so
# THANKS only makes a recovered phrase containing nothing else suspect.
HALLUCINATIONS = (
    "感谢观看",
    "感謝觀看",
    "谢谢观看",
    "謝謝觀看",
    "感谢收看",
    "感謝收看",
    "欢迎订阅",
    "歡迎訂閱",
    "请订阅",
    "請訂閱",
    "字幕由",
    "字幕提供",
    "点赞订阅",
    "點讚訂閱",
    "amara.org",
)
THANKS = ("谢谢", "謝謝", "谢谢大家", "謝謝大家")
SECOND_OPINIONS = {
    "zipformer_ctc": "csukuangfj/sherpa-onnx-zipformer-ctc-zh-int8-2025-07-03",
    "sensevoice": "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
}
OCR = ("PPOCRV6", "CH", "SMALL")


def units(text):
    """Character units with width, case, spacing and punctuation normalized.
    Homophones, numbers and simplified/traditional variants remain review signals.
    """
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


# ---- spoken: a future dub into Chinese (not an enabled pair) ----

VOICES = ("actor",)
JOIN = ""


def speakable(text):
    return text


# ---- written: track names and subtitles ----

TITLES = {
    "dub": {"actor": "中文配音（演员原声）"},
    "subs": {"actor": "中文（演员原声配音）"},
    "signs": "中文（画面文字）",
    "subtitles": "中文（字幕）",
    "transcript": "中文 (transcript)",
    "original": "中文 (original)",
}
FONT = "Microsoft YaHei"
READING_CPS = 9  # characters a second a subtitle can be read at in comfort


def subtitle(text):
    """Wrap a long unspaced cue near its middle, preferably at punctuation."""
    if len(text) <= 22 or "\n" in text:
        return text
    mid = len(text) / 2
    stops = "，。！？；：、!?…）】」』"
    breaks = [i + 1 for i, c in enumerate(text[:-1]) if c in stops + " 　" and text[i + 1] not in stops]
    cut = min(breaks, key=lambda i: abs(i - mid)) if breaks else round(mid)
    if abs(cut - mid) > len(text) / 4:
        cut = round(mid)
    return text[:cut].rstrip() + "\n" + text[cut:].lstrip()
