"""Audition a directed background repair before rendering.

    ambience.py sample-01
    ambience.py sample-01 --context 1.5
    ambience.py sample-01 --context 1.5 --scene

Each render.ambience entry gives start/end in part seconds, an optional
source start, stem (vocals or bed), gain, attack and release (seconds).
Only a director can decide whether the source is free of unwanted speech.
"""

import argparse
from contextlib import contextmanager, nullcontext
import math
import os
from pathlib import Path
import shutil
import tempfile
import time

import core
import gpulock


def validate(edits):
    if not isinstance(edits, list):
        raise ValueError("render.ambience must be a list")
    for i, edit in enumerate(edits):
        label = f"render.ambience[{i}]"
        if (
            not isinstance(edit, dict)
            or not {"start", "end"} <= edit.keys()
            or edit.keys() - {"start", "end", "source", "stem", "gain", "attack", "release"}
        ):
            raise ValueError(f"{label} needs start, end and only supported fields")
        for key, value in edit.items():
            if key == "stem":
                if value not in ("vocals", "bed"):
                    raise ValueError(f"{label}.stem must be vocals or bed")
                if value == "bed" and "source" not in edit:
                    raise ValueError(f"{label} needs an explicit bed source")
                continue
            if type(value) not in (int, float) or not 0 <= value < math.inf:
                raise ValueError(f"{label}.{key} must be a finite non-negative number")
        if edit["end"] <= edit["start"] or min(edit.get(k, 1) for k in ("gain", "attack", "release")) <= 0:
            raise ValueError(f"{label} needs positive duration, gain and fades")


def corrected(folder, edits, lines):
    """Return the repaired bed, sample rate and subtype without modifying the originals."""
    import numpy as np
    import soundfile as sf

    validate(edits)
    bed = folder / "no_vocals.wav"
    needs_vocals = any(edit.get("stem", "vocals") == "vocals" for edit in edits)
    with sf.SoundFile(bed) as f, sf.SoundFile(folder / "vocals.wav") if needs_vocals else nullcontext() as vocals:
        sr, subtype = f.samplerate, f.subtype
        out = f.read(dtype="float64", always_2d=True)
        if vocals is not None and (vocals.samplerate != sr or vocals.channels not in (1, out.shape[1])):
            raise ValueError("incompatible separated stems")
        for edit in edits:
            # Read from the untouched file even if a previous edit covered the donor.
            donor = f if edit.get("stem") == "bed" else vocals
            start, end = edit["start"], edit["end"]
            source = edit.get("source", start)
            if end > len(out) / sr or source > len(donor) / sr:
                raise ValueError("ambience outside part")
            a, b, s = [round(t * sr) for t in (start, end, source)]
            n = b - a
            if n < 3 or s + n > len(donor):
                raise ValueError("ambience source too short")
            x = np.arange(n)
            fades = np.minimum(
                1, np.minimum(x / (sr * edit.get("attack", 0.05)), (n - 1 - x) / (sr * edit.get("release", 0.08)))
            )
            # Preserve the gaps between speakers and the edges of dialogue windows.
            gate = np.zeros(n)
            for line in lines:
                left, right = round(line["start"] * sr) - a, round(line["end"] * sr) - a
                if left < n and right > 0:
                    gate = np.maximum(gate, np.minimum(x - left, right - 1 - x) / (0.01 * sr))
            if not np.any(gate > 0):
                raise ValueError(f"ambience {start:g}-{end:g} misses all dialogue windows")
            donor.seek(s)
            clip = donor.read(n, dtype="float64", always_2d=True)
            change = clip * (np.minimum(gate, fades) * edit.get("gain", 1))[:, None]
            repaired = out[a:b] + change
            peak = 1 - 2**-15 if subtype == "PCM_16" else 1
            if not np.isfinite(repaired).all() or np.any((change != 0) & ((repaired > peak) | (repaired < -1))):
                raise ValueError(f"ambience {start:g}-{end:g} would clip or has invalid samples")
            out[a:b] = repaired
    return out, sr, subtype


@contextmanager
def stable_bed(folder):
    """Fork only pristine stems. A killed render leaves its original for recovery."""
    bed = folder / "no_vocals.wav"
    backup = folder / "no_vocals.before-repair.wav"
    if not folder.exists():
        # Let the backend report a missing source job when forking.
        yield bed, backup
        return
    with (folder / "ambience.lock").open("a+b") as lock:
        while True:
            try:
                gpulock._try_lock(lock)
                break
            except OSError:
                time.sleep(0.2)
        if backup.exists():
            raise ValueError(f"interrupted ambience render: inspect {bed} and restore {backup} first")
        yield bed, backup


@contextmanager
def render_bed(folder, mode, lines):
    """Use a working copy through export. Never write through a fork's hard link."""
    import soundfile as sf

    edits = mode.get("ambience", [])
    if edits == [] and not (folder / "no_vocals.before-repair.wav").exists():
        yield
        return
    with stable_bed(folder) as (bed, backup):
        data, sr, subtype = corrected(folder, edits, lines)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            patched = Path(temp) / "bed.wav"
            sf.write(patched, data, sr, subtype=subtype)
            info = sf.info(patched)
            if (info.frames, info.channels, info.samplerate) != (len(data), data.shape[1], sr):
                raise ValueError("invalid repaired background")
            try:
                os.link(bed, backup)
            except OSError:
                shutil.copyfile(bed, backup)
            try:
                patched.replace(bed)
                yield
            finally:
                if bed.exists() and backup.samefile(bed):
                    backup.unlink()
                else:
                    backup.replace(bed)


def preview_ranges(edits, sr, frames, context):
    """With explicit context, play adjacent edits as one continuous comparison."""
    if context is not None and (not math.isfinite(context) or context < 0):
        raise ValueError("context must be finite and non-negative")
    pad = 0.3 if context is None else min(context, frames / sr)
    spans = [
        (max(0, round((edit["start"] - pad) * sr)), min(frames, round((edit["end"] + pad) * sr))) for edit in edits
    ]
    if context is None:
        return spans
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def dialogue_mask(lines, start, stop, sr):
    """Approximate VoiceStudio's dialogue-only mix at the stem rate, before retiming."""
    import numpy as np

    intervals = []
    for a, b in sorted((line["start"], line["end"]) for line in lines):
        if b <= a:
            continue
        if intervals and a <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], b)
        else:
            intervals.append([a, b])
    mask = np.zeros(stop - start)
    for a, b in intervals:
        first, last = max(start, math.ceil(a * sr)), min(stop, math.ceil(b * sr))
        if first < last:
            times = np.arange(first, last) / sr
            fade = min(0.01, (b - a) / 2)
            mask[first - start : last - start] = np.clip(np.minimum(times - a, b - times) / fade, 0, 1)
    return mask[:, None]


def preview(part, context=None, *, scene=False):
    import numpy as np
    import soundfile as sf

    script = core.load_json(core.part_dir(part) / "script.json", {})
    edits = script.get("render", {}).get("ambience")
    if not edits or not core.job_of(part):
        raise ValueError("choose a directed job part with render.ambience")
    folder = core.vs_job(part)
    with stable_bed(folder) as (bed, _):
        data, sr, _ = corrected(folder, edits, script["lines"])
        chunks = []
        with sf.SoundFile(bed) as original, sf.SoundFile(folder / "audio_hq.wav") if scene else nullcontext() as source:
            if scene and (
                source.samplerate != sr
                or source.channels != original.channels
                or abs(len(source) - len(data)) > sr * 0.1
            ):
                raise ValueError("scene preview requires aligned source and background audio")
            for a, b in preview_ranges(edits, sr, len(data), context):
                if scene:
                    b = min(b, len(source))
                    if b <= a:
                        raise ValueError("scene preview outside original audio")
                print(f"{a / sr:.3f}–{b / sr:.3f}s before and after")
                original.seek(a)
                before, after = original.read(b - a, always_2d=True), data[a:b]
                if scene:
                    source.seek(a)
                    mask = dialogue_mask(script["lines"], a, b, sr)
                    outside = source.read(b - a, always_2d=True) * (1 - mask)
                    before, after = outside + before * mask, outside + after * mask
                gap = np.zeros((round(sr * 0.35), data.shape[1]))
                chunks.extend([before, gap, after, gap])
    out = core.job_dir(core.job_of(part)) / "scratch" / f"{part}-ambience-{time.time_ns()}.wav"
    out.parent.mkdir(exist_ok=True)
    sf.write(out, np.concatenate(chunks), sr)
    print(f"Before then after each interval, without dubbed speech: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part")
    parser.add_argument(
        "--context", type=float, help="pad both sides by this many seconds and group overlapping previews"
    )
    parser.add_argument(
        "--scene", action="store_true", help="play the original mix outside spoken windows in both previews"
    )
    args = parser.parse_args()
    try:
        preview(args.part, args.context, scene=args.scene)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
