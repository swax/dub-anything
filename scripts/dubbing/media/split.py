"""Cut a long video into ~N-minute parts at pauses in speech, to dub part by part.

Usage: scripts/media.py split <video> [--minutes 3] [--whole A-B ...] [--out DIR] [--dry-run] [--encoder auto|h264_nvenc|libx264]
Silero VAD over the full mix finds the gaps between speech; near each N-minute
mark (+-30 s) the longest gap wins, one with a shot change inside counting double:
scenes change there. The cut goes onto that shot change, else to the gap's
quietest point (its middle on a flat bed), so no line is split. The detector misses
shouts and lines under music, so a gap holding sound as loud as the speech around
it loses to a calm one of 1.5 s or more, and is marked "review this cut" when it
wins anyway, and a shot change counts only where the sound is 6 dB under the speech.
--whole A-B (seconds, repeatable) cuts exactly at A and B and keeps
that stretch as one part: a block of songs, a commercial break, a splice
between two recordings. --dry-run prints the cuts without writing anything, to
check them before the encode. Parts are re-encoded so cuts are frame-accurate and dubbed parts can
be joined back without drift. Writes <out>/<stem>-NN.mp4 and <out>/parts.json
(default out: <stem>-parts beside the video).
"""

import argparse
import itertools
import os
import pathlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from dubbing import core
from dubbing.media.split_points import plan_cuts
from dubbing.media.video_encoding import video_args

SR = 16000


def frame_duration(video):
    """Length of a source frame in seconds, for frame-accurate cuts."""
    rate = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                           "-of", "csv=p=0", str(video)], capture_output=True, text=True).stdout.strip() or "30000/1001"  # fmt: skip
    num, den = (int(x) for x in rate.split("/"))
    if num <= 0 or den <= 0:
        raise ValueError(f"invalid frame rate {rate} for {video}")
    return den / num


def detect_pauses(video):
    """Find the gaps between speech segments in the full mix."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    print(f"voice activity in {video.name}")
    audio = decode_audio(str(video), sampling_rate=SR)
    speech = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=100))
    return audio, [(a["end"] / SR, b["start"] / SR) for a, b in itertools.pairwise(speech)]


def shot_changes(video):
    """The picture's hard cuts, in seconds: the first frame of each new shot. Read in slices at once."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True)  # fmt: skip
    duration = float(probe.stdout.strip() or 0)
    slices = min(16, max(1, (os.cpu_count() or 2) // 2))
    step = duration / slices

    def read(i):
        # A slice's first frame has none before it to compare with, so slices overlap.
        start = max(0.0, i * step - 1)
        # Rough decoding and scaling score cuts the same in half the time.
        scored = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-skip_loop_filter", "all",
                                 "-ss", f"{start:.3f}", "-t", f"{(i + 1) * step - start:.3f}", "-i", str(video),
                                 "-map", "0:v:0", "-vf", "scale=320:-2:flags=fast_bilinear,"
                                 "select='gte(scene,0)',metadata=print:file=-", "-f", "null", "-"],
                                capture_output=True, text=True, errors="replace")  # fmt: skip
        frames = re.findall(r"pts_time:([\d.]+)\s+lavfi\.scene_score=([\d.]+)", scored.stdout)
        return [round(start + t, 3) for t in standing_out([(float(t), float(score)) for t, score in frames])]

    with ThreadPoolExecutor(slices) as pool:
        found = sorted(t for part in pool.map(read, range(slices)) for t in part)
    # The overlaps list a cut twice, a millisecond apart at most.
    return [t for before, t in zip([-1.0, *found], found) if t - before > 0.01]


def standing_out(frames, least=0.1, times=3):
    """Times of the frames whose change stands out from the frames beside them: (time, scene score) pairs in.

    How high a cut scores depends on the picture: 0.22 to 0.32 in one softly coloured film with
    black bars at its sides, where ffmpeg's customary 0.3 missed most cuts, yet no other
    frame passed 0.08. A flash changes two frames in a row and a pan all of them."""
    scores = [0.0, *(score for _, score in frames), 0.0]
    return [
        t
        for (t, score), before, after in zip(frames, scores, scores[2:])
        if score >= least and score >= times * max(before, after)
    ]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("video")
    p.add_argument("--minutes", type=float, default=3)
    p.add_argument(
        "--whole",
        action="append",
        default=[],
        metavar="A-B",
        help="keep A-B (seconds) as one part, cut exactly at its ends (repeatable)",
    )
    p.add_argument("--out")
    p.add_argument("--dry-run", action="store_true", help="print the cuts and why, write nothing: review them first")
    # auto: VideoToolbox on macOS, NVENC on Windows/NVIDIA when it works, else libx264.
    p.add_argument("--encoder", default="auto")
    args = p.parse_args()
    video = pathlib.Path(args.video).resolve()
    out = pathlib.Path(args.out) if args.out else video.parent / f"{video.stem}-parts"
    try:
        frame = frame_duration(video)
        with ThreadPoolExecutor(1) as side:  # the picture is read while the sound is
            looking = side.submit(shot_changes, video)
            audio, gaps = detect_pauses(video)
            shots = looking.result()
        print(f"{len(shots)} shot changes in the picture")
        cuts = plan_cuts(audio, SR, gaps, frame, args.minutes * 60, args.whole, shots)
    except ValueError as error:
        p.error(str(error))
    if not args.dry_run:
        out.mkdir(parents=True, exist_ok=True)
        encoding = video_args(args.encoder, split=True)
    parts = []
    for i, (a, b) in enumerate(itertools.pairwise(cuts), 1):
        name = f"{video.stem}-{i:02d}"
        dst = out / f"{name}.mp4"
        print(f"{name}: {a:7.2f}-{b:7.2f}s")
        if args.dry_run:
            continue
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-i", str(video), "-t", f"{b - a:.3f}",
                        "-map", "0:v:0", "-map", "0:a:0", *encoding, "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart", str(dst)], check=True)  # fmt: skip
        parts.append({"name": name, "file": str(dst), "start": a, "end": b})
        # The runner prepares these while the rest encode.
        core.save_json(out / core.PARTIAL_SPLIT, {"video": str(video), "parts": parts}, indent=2)
    if args.dry_run:
        print(f"{len(cuts) - 1} parts planned, nothing written (--dry-run)")
        return
    # The runner takes the manifest's existence as proof every encode succeeded.
    core.save_json(out / "parts.json", {"video": str(video), "parts": parts}, indent=2)
    (out / core.PARTIAL_SPLIT).unlink(missing_ok=True)
    print(f"wrote {len(parts)} parts to {out}")
