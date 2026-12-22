"""Make a short listening reel of isolated quiet sounds before the main speech.

    scripts/take_starts.py episode-01 episode-02

Run on final parts before cleanup. A breath or a hesitant word can look just
like leaked reference speech. This tool never queues a retake or alters QA.
"""

import argparse
import hashlib
import io
from pathlib import Path
import tempfile

import numpy as np
import soundfile as sf

import core
import dub_anything as runner
from voicecast import line_id


def opening(audio, rate):
    """Return the start of the main sound and the preceding pause in frames of 10 ms."""
    step = round(rate / 100)
    if not step or len(audio) < 0.65 * rate:
        return None
    frames = audio[: len(audio) // step * step].reshape(-1, step)
    db = 10 * np.log10(np.mean(frames**2, axis=1) + 1e-12)
    loud = np.percentile(db, 94)
    active = np.flatnonzero(db > max(-59, loud - 24))
    # Prioritize brief, softer bursts close to the start. Most ordinary
    # clause breaks have equally loud speech on both sides of the gap.
    for i in np.flatnonzero(np.diff(active) >= 15):
        start, end = active[0], active[i] + 1
        if start >= 22 or end - start > 52:
            break
        if end - start < 14 or i < 7 or len(active) - i - 1 < 19:
            continue
        if 3 <= loud - np.percentile(db[start:end], 94) <= 17:
            return int(active[i + 1]), int(active[i + 1] - end)
    return None


def make(names):
    slug = core.job_of(names[0])
    if not slug or any(core.job_of(name) != slug for name in names):
        raise ValueError("give rendered parts of one job")
    core.use_job(slug)
    rows, clips = [], []
    count = pos = 0
    rate = None
    for name in names:
        script = runner.load_script(name)
        if script is None:
            raise ValueError(f"{name}: missing script")
        if not script["lines"]:
            continue
        state = core.load_json(core.part_dir(name) / "state.json", {})
        if (
            state.get("stage") != "final"
            or state.get("problem")
            or not runner.rendered_from(state, script)
            or runner.cast_changed(state, script)
        ):
            raise ValueError(f"{name}: wait for a final render of the current script and cast")
        job = core.segments_of(name)["job_id"]
        for i, line in enumerate(script["lines"]):
            lid = line_id(line)
            raw = core.take_wav(job, lid, core.langs(name)[1]).read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            if state.get("qa_take_hashes", {}).get(lid) != sha:
                raise ValueError(f"{name} L{i:02}: missing QA receipt or changed take")
            samples, sr = sf.read(io.BytesIO(raw), always_2d=True)
            if not len(samples) or not np.isfinite(samples).all():
                raise ValueError(f"{name} L{i:02}: invalid audio")
            mono = samples.mean(axis=1)
            count += 1
            hit = opening(mono, sr)
            if not hit:
                continue
            if rate is not None and sr != rate:
                raise ValueError("review parts with different take sample rates separately")
            rate = sr
            resume, pause = hit
            clip = mono[: resume * round(sr / 100) + round(0.6 * sr)].copy()
            clip *= 0.75 / np.max(np.abs(clip))
            fade = round(0.01 * sr)
            clip[-fade:] *= np.linspace(1, 0, fade)
            rows.append(
                dict(
                    part=name,
                    line=i,
                    text=line["text"],
                    start=line["start"],
                    reel=pos / sr,
                    pause_ms=pause * 10,
                    sha256=sha,
                )
            )
            gap = np.zeros(round(sr * 0.25))
            clips.extend([clip, gap])
            pos += len(clip) + len(gap)
    print(f"{len(rows)} openings to listen to from {count} takes")
    if not rows:
        return None
    scratch = core.job_dir(slug) / "scratch"
    scratch.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="starts-", dir=scratch))
    sf.write(out / "starts.wav", np.concatenate(clips), rate)
    core.save_json(out / "cues.json", rows)
    for row in rows:
        print(f"{row['reel']:6.2f}s  {row['part']} L{row['line']:02}  {row['text']}")
    print(out)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("names", nargs="+", metavar="part")
    try:
        make(ap.parse_args().names)
    except (ValueError, OSError, KeyError, TypeError, sf.LibsndfileError, runner.ScriptError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
