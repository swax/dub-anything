"""Keep the sound of the room under the dubbed lines.

Usage: scripts/audio.py room <part> [<part> ...]    the windows that get it, and how much

Between the lines the original soundtrack plays, with the hiss, hum or air of the
place. Inside a line's window only the separated background does. Where the
separator took that air for part of the voice, the pauses between the English words
fall silent: the room goes out at every line and comes back after it.

The assembly puts back what is missing (restore): noise with the spectrum and level
of the scene's own quietest moments, only inside the windows whose background has
lost it. The quietest moments come from the original around the line, pauses in the
actor's speech included, so a scene full of talk has some too. Noise repeats nothing
and holds no words. The takes, the background and everything between the lines stay
as they are, so nothing renders again.

Noise can't stand in for a sound that comes and goes, such as a chant or an engine
passing. Where the original gets much quieter than that room inside the window itself,
nothing is added and the window is listed as not steady: carry the sound on from a
stretch nearby with render.ambience (docs/directing/ambience.md).

Windows with a repair of the director's own are left to it: a "voice_free" stretch or a
render.ambience edit. An empty "room_tone" list in the script turns this off for the part.
"""

import argparse
import math
import zlib

import numpy as np

from dubbing import core
from dubbing.audio.ambience import dialogue_mask

FRAME, HOP = 2048, 1024  # samples of the 44.1 kHz stems: 46 ms every 23 ms
AROUND = 6.0  # s of the original on both sides of a window that tell what the room sounds like
QUIET = 10  # percentile of a band's frames taken for the room alone
BELOW = -0.8416  # its z-score among the pauses: they are about half the frames, so a tenth of all is a fifth of them
MISSING = 6.0  # dB the background has to lie under the room (A-weighted) before anything is added
LOWEST = -70.0  # dBFS, A-weighted: a room this quiet isn't missed
LOUDEST = -40.0  # dBFS, A-weighted: more than this is a crowd or an engine, which noise can't stand in for
PAUSE = 4  # frames in a row, 0.1 s, that show how quiet the original gets inside a window
UNSTEADY = 10.0  # dB below the room that such a pause may lie. Steady air stayed within 7, a chant fell 15
BANDS = np.geomspace(60, 18000, 26)  # Hz, about three to an octave
TAPS = 2047


def a_weight(hz):
    """The ear's sensitivity by frequency, as a power ratio (IEC 61672 A)."""
    f = np.asarray(hz, dtype=float) ** 2
    ra = 12194**2 * f**2 / ((f + 20.6**2) * np.sqrt((f + 107.7**2) * (f + 737.9**2)) * (f + 12194**2))
    return (ra * 10 ** (2.0 / 20)) ** 2


def spectra(audio, rate):
    """(frame centres in s, power by band and frame for mid and side, bins in each band)."""
    window = np.hanning(FRAME).astype(np.float32)
    channels = audio.mean(axis=1), (audio[:, 0] - audio[:, -1]) / 2
    count = max(0, 1 + (len(audio) - FRAME) // HOP)
    hz = np.fft.rfftfreq(FRAME, 1 / rate)
    edges = np.searchsorted(hz, BANDS)
    edges = np.maximum.accumulate(np.maximum(edges, np.arange(len(edges)) + edges[0]))
    power = np.zeros((2, len(BANDS) - 1, count))
    for c, channel in enumerate(channels):
        frames = np.lib.stride_tricks.sliding_window_view(channel.astype(np.float32), FRAME)[::HOP]
        for at in range(0, count, 64):  # small pieces stay in the processor's cache
            half = np.fft.rfft(frames[at : at + 64] * window, axis=1)[:, : edges[-1]]
            power[c, :, at : at + 64] = np.add.reduceat(half.real**2 + half.imag**2, edges[:-1], axis=1).T
    power /= np.sum(window**2)
    return (np.arange(count) * HOP + FRAME / 2) / rate, power, np.diff(edges)


def steady(power, bins):
    """The mean power of the steady noise under what varies, band by band.

    The quietest frames of steady noise lie below its mean, and further below in a narrow
    band, where fewer bins average out: by the chi-squared distribution (Wilson-Hilferty)."""
    free = 2 / 9 / np.maximum(2.0, 2 * bins / 1.5)  # Hann bins overlap, so 1.5 of them count for one
    return np.percentile(power, QUIET, axis=-1) / (1 - free + BELOW * np.sqrt(free)) ** 3


def loudness(power):
    """A-weighted level of band powers (mid and side together), in dBFS."""
    centres = np.sqrt(BANDS[:-1] * BANDS[1:])
    # The two sides of a one-sided spectrum, over the bins of a frame: Parseval.
    return 10 * math.log10(float((power * a_weight(centres)).sum()) * 2 / FRAME + 1e-12)


def pause(power):
    """The A-weighted level of the quietest PAUSE frames in a row, in dBFS."""
    runs = np.lib.stride_tricks.sliding_window_view(power, PAUSE, axis=-1).mean(axis=-1)
    return min(loudness(runs[..., i]) for i in range(runs.shape[-1]))


def windows(lines):
    """The lines' windows, those that touch as one: [(start, end)]."""
    out = []
    for a, b in sorted((line["start"], line["end"]) for line in lines):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        elif b > a:
            out.append([a, b])
    return [tuple(w) for w in out]


def off(name, script):
    """Whether a part gets no room tone: it has no lines, or its script says so."""
    if script.get("room_tone"):
        raise SystemExit(
            f'{name}: "room_tone" can only be [], which turns the repair off. '
            "Carry a sound on with render.ambience (docs/directing/ambience.md)"
        )
    return not script.get("lines") or script.get("room_tone") == []


def missing(original, background, script, rate):
    """The windows whose background has lost the room, as two lists: those to fill, and those
    where it isn't steady enough for noise. Each window is (start, end, room dB, background dB,
    what's missing: power per Hz for mid and side, by band)."""
    own = [script.get("voice_free"), script.get("render", {}).get("ambience")]
    taken = [(s["start"], s["end"]) for repairs in own for s in repairs or []]
    at, room, bins = spectra(original, rate)
    _, bed, _ = spectra(background, rate)
    found, unsteady = [], []
    for a, b in windows(script["lines"]):
        if any(a < z and b > s for s, z in taken):
            continue
        near, inside = (at > a - AROUND) & (at < b + AROUND), (at > a) & (at < b)
        said, inside = room[..., inside], inside[: bed.shape[-1]]
        if near.sum() < 40 or inside.sum() < PAUSE:
            continue
        there, left = steady(room[..., near], bins), steady(bed[..., : len(inside)][..., inside], bins)
        level, kept = loudness(there), loudness(np.minimum(there, left))
        if LOWEST <= level <= LOUDEST and level - kept >= MISSING:
            kind = unsteady if level - pause(said) > UNSTEADY else found
            kind.append((a, b, level, kept, np.maximum(0, there - left) / bins / rate))
    return found, unsteady


def noise(density, length, rate, seed):
    """Stereo noise with this power per Hz in each band (mid and side), the same every time."""
    rng = np.random.default_rng(seed)
    hz = np.fft.rfftfreq(FRAME, 1 / rate)
    centres = np.sqrt(BANDS[:-1] * BANDS[1:])
    size = 1 << (length + TAPS).bit_length()
    channels = []
    for band in density:
        shape = np.interp(np.log(np.maximum(hz, 1)), np.log(centres), np.sqrt(band * rate))
        shape[(hz < BANDS[0]) | (hz > BANDS[-1])] = 0
        taps = np.roll(np.fft.irfft(shape), TAPS // 2)[:TAPS] * np.hanning(TAPS)
        white = rng.standard_normal(length + TAPS - 1)
        channels.append(np.fft.irfft(np.fft.rfft(white, size) * np.fft.rfft(taps, size), size)[TAPS - 1 :][:length])
    mid, side = channels
    return np.stack([mid + side, mid - side], axis=1)


def add(mix, found, lines, rate, seed):
    """`mix` with the room put back in the windows of missing(), faded as the lines are."""
    out = mix.copy()
    for i, (a, b, _, _, density) in enumerate(found):
        first, last = round(a * rate), min(round(b * rate), len(mix))
        if last > first:
            tone = noise(density, last - first, rate, [seed, i])
            out[first:last] += tone * dialogue_mask(lines, first, last, rate)
    return out


def stems(name):
    """(original, separated background, rate) of a part, or None when they are gone."""
    import soundfile as sf

    folder = core.vs_job(name)
    paths = [folder / "audio_hq.wav", folder / "no_vocals.wav"]
    if not all(p.exists() for p in paths):
        return None
    (original, rate), (background, other) = (sf.read(p, always_2d=True) for p in paths)
    if rate != other:
        raise ValueError(f"{name}: the stems have different sample rates")
    return original, background, rate


def restore(mix_path, name, script):
    """A copy of a part's mix beside it with the room put back, or the mix itself."""
    import soundfile as sf

    from dubbing.audio.voice_free import RATE, decode

    if off(name, script):
        return mix_path
    if not (audio := stems(name)):
        print(f"  {mix_path.stem}: its stems are gone, so no room tone is put back")
        return mix_path
    found, unsteady = missing(*audio[:2], script, audio[2])
    for a, b, *_ in unsteady:
        print(f"  {mix_path.stem}: the sound lost under {a:.2f}-{b:.2f} isn't steady, so no room tone is put there")
    if not found:
        return mix_path
    path = mix_path.with_suffix(".room.flac")
    mix = add(decode(mix_path), found, script["lines"], RATE, zlib.crc32(name.encode()))
    sf.write(path, np.clip(mix, -1, 1), RATE, subtype="PCM_24")
    print(f"  {mix_path.stem}: room tone put back under {len(found)} of {len(windows(script['lines']))} windows")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", nargs="+")
    for name in ap.parse_args().part:
        script = core.load_json(core.part_dir(name) / "script.json") or {}
        if off(name, script):
            print(f"{name}: " + ("turned off in its script" if script.get("lines") else "no lines"))
            continue
        audio = stems(name)
        if not audio:
            print(f"{name}: its stems are gone")
            continue
        found, unsteady = missing(*audio[:2], script, audio[2])
        print(f"{name}: room tone goes under {len(found)} of {len(windows(script['lines']))} windows")
        for note, those in (("", found), ("NOT STEADY, see docs/directing/ambience.md  ", unsteady)):
            for a, b, level, kept, _ in those:
                said = " / ".join(line["text"] for line in script["lines"] if line["start"] < b and line["end"] > a)
                print(f"  {a:7.2f}-{b:7.2f}  room {level:4.0f} dBA, background {kept:4.0f}  {note}{said[:60]}")
