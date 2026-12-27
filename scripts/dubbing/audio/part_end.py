"""Put back the end of a part's sound that its export can lose.

The backend stops a part's sound with its picture (ffmpeg -shortest). The two are equally long but for the
rounding of the cut, and a sound that is a fraction of a millisecond longer loses the encoder's last frame
altogether: up to 23 ms. Two parts in five did. Padded with silence, the film dropped out for that long
before the next part, a faint tick wherever the place itself isn't silent.

Where no line plays the dub is the original sound, so the assembly takes the missing end from the part's own
file (restore). A line that runs to the end of its part keeps its silence: the actor may be speaking there.
"""

import subprocess

import numpy as np

from dubbing.audio.ambience import dialogue_mask
from dubbing.audio.voice_free import RATE, decode

LEAST = 0.0015  # s: the times of a part's ends are each rounded to 1 ms
FADE = 0.005  # s in which the original takes over from the mix


def length(path):
    """Seconds of sound in a file."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=duration", "-of", "csv=p=0"]
    return float(subprocess.run([*cmd, str(path)], capture_output=True, encoding="utf-8", check=True).stdout)


def fill(mix, own, lines, rate):
    """`mix` made as long as the part's own sound, which plays in the end it lacks (samples x channels)."""
    first = max(0, len(mix) - round(FADE * rate))
    out = np.concatenate([mix, np.zeros((len(own) - len(mix), mix.shape[1]))])
    ramp = np.clip(np.arange(len(own) - first) / max(1, len(mix) - first), 0, 1)
    weight = ramp[:, None] * (1 - dialogue_mask(lines, first, len(own), rate))
    out[first:] += weight * (own[first:] - out[first:])
    return out


def restore(mix_path, own_path, script, duration):
    """A copy of a part's mix beside it at its whole length, or the mix itself when nothing is missing."""
    import soundfile as sf

    lost = duration - length(mix_path)
    if lost < LEAST:
        return mix_path
    if not own_path.exists():
        print(f"  {mix_path.stem}: its last {lost * 1000:.0f} ms are silent, and the part's own file is gone")
        return mix_path
    mix, own = decode(mix_path), decode(own_path)[: round(duration * RATE)]
    if len(own) <= len(mix):  # the film's own sound ends here too
        return mix_path
    path = mix_path.with_suffix(".whole.flac")
    sf.write(path, np.clip(fill(mix, own, script["lines"], RATE), -1, 1), RATE, subtype="PCM_24")
    print(f"  {mix_path.stem}: the last {1000 * (len(own) - len(mix)) / RATE:.0f} ms, lost in the export, put back")
    return path
