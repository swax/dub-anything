"""Where the picture changes shot: for cutting parts, timing signs and picturing a part.

Standard library and ffmpeg only: the OCR environment uses it too.
"""

import itertools
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from dubbing.runtime import cpus


def length(video):
    """A video's duration in seconds, 0 when it can't be read."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True)  # fmt: skip
    try:
        return float(probe.stdout.strip())
    except ValueError:
        return 0.0


def changes(video, start=0.0, end=None):
    """The picture's hard cuts between two times, in seconds: the first frame of each new shot.

    Read in slices at once, each on a decoder thread of its own."""
    end = end or length(video)
    if end <= start:
        return []
    slices = max(1, min(16, cpus.available() // 2, int((end - start) / 10)))
    step = (end - start) / slices

    def read(i):
        # A slice's first frame has none before it to compare with, so slices overlap.
        first = max(start, start + i * step - 1)
        # Rough decoding and scaling score cuts the same in half the time.
        # Without -filter_threads every slice starts a thread per core, past what a rented box allows.
        scored = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-filter_threads", "1",
                                 "-threads", "1", "-skip_loop_filter", "all",
                                 "-ss", f"{first:.3f}", "-t", f"{start + (i + 1) * step - first:.3f}", "-i", str(video),
                                 "-map", "0:v:0", "-vf", "scale=320:-2:flags=fast_bilinear,"
                                 "select='gte(scene,0)',metadata=print:file=-", "-f", "null", "-"],
                                capture_output=True, text=True, errors="replace")  # fmt: skip
        if scored.returncode:  # not a stretch without cuts
            raise RuntimeError(f"ffmpeg couldn't read {video} from {first:.1f} s: {scored.stderr.strip()[-300:]}")
        frames = re.findall(r"pts_time:([\d.]+)\s+lavfi\.scene_score=([\d.]+)", scored.stdout)
        return [round(first + t, 3) for t in standing_out([(float(t), float(score)) for t, score in frames])]

    with ThreadPoolExecutor(slices) as pool:
        found = sorted(t for part in pool.map(read, range(slices)) for t in part)
    # The overlaps list a cut twice, a millisecond apart at most.
    return [t for before, t in zip([-1.0, *found], found) if t - before > 0.01]


def standing_out(frames, least=0.1, times=3, reach=0.25):
    """Times of the frames whose change stands out from the frames beside them: (time, scene score) pairs in.

    How high a cut scores depends on the picture: 0.22 to 0.32 in one softly coloured film with
    black bars at its sides, where ffmpeg's customary 0.3 missed most cuts, yet no other
    frame passed 0.08. A flash changes two frames in a row and a pan all of them.

    A film converted to another frame rate moves in jerks: in one shown at 30 frames a second, a
    pan jumped every fifth frame, each jump as far above its neighbours as a cut. They were 1,291
    of the 1,597 changes found there. So a cut also scores twice as high as anything else within
    `reach` seconds."""
    scores = [0.0, *(score for _, score in frames), 0.0]
    found = []
    for i, ((t, score), before, after) in enumerate(zip(frames, scores, scores[2:])):
        if score < least or score < times * max(before, after):
            continue
        around = [*itertools.takewhile(lambda f: t - f[0] < reach, reversed(frames[:i])),
                  *itertools.takewhile(lambda f: f[0] - t < reach, itertools.islice(frames, i + 1, None))]  # fmt: skip
        if all(score >= 2 * other for _, other in around):
            found.append(t)
    return found
