"""Speaker embeddings, cached vectors and cast centroids for source audio."""

import glob
import hashlib
import json
import os
import re
import sys

import numpy as np

from dubbing.casting.voicecast import load_voices, voice_clips, voice_path
from dubbing.core import (
    HF_CACHE,
    JOBS,
    VOICE_SUFFIX,
    base_part,
    borrowed_casts,
    bulk_of,
    job_of,
    load_json,
    part_dir,
    script_files,
    update_json,
    voices_dir,
)
from dubbing.runtime.gpulock import hold_gpu

SR = 16000
MODEL = "wespeaker-voxceleb-resnet34-LM"

PYANNOTE_TORCHAUDIO = ("AudioMetaData", "info", "list_audio_backends")


def pyannote_compat(vs_dir=None):
    """Let pyannote.audio 3.x import on torchaudio 2.9 or later.

    torchaudio 2.9 removed the three names pyannote 3.x uses at import and when it
    builds its audio reader. The backend restores them with its own adapter
    (VoiceStudio's services/pyannote_audio_compat.py); load that file on its own,
    without the backend package around it, so every caller of `embedder` gets the
    same adapter as diarisation does. A torchaudio that still has them (2.8, kept
    for AMD's ROCm build) needs nothing."""
    import torchaudio

    if all(hasattr(torchaudio, name) for name in PYANNOTE_TORCHAUDIO):
        return False
    import importlib.util

    if vs_dir is None:
        from dubbing.runtime.backend import VS_DIR as vs_dir
    path = vs_dir / "backend" / "services" / "pyannote_audio_compat.py"
    if not path.is_file():
        raise SystemExit(
            f"torchaudio {torchaudio.__version__} lacks what pyannote.audio needs, and this VoiceStudio has "
            f"no adapter for it ({path}): update vendor/VoiceStudio (python scripts/setup.py --init-only)"
        )
    spec = importlib.util.spec_from_file_location("voicestudio_pyannote_audio_compat", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ensure_pyannote_audio_compat()


def embedder():
    # About 40 ms a phrase on the CPU: where Whisper runs on the CPU too (AMD, Apple),
    # so do the embeddings, and drafting never holds the GPU while a part renders.
    import torch

    from dubbing.audio.whisper_safe import whisper_on_gpu

    gpu = whisper_on_gpu() and torch.cuda.is_available()
    if gpu:
        hold_gpu()
    pyannote_compat()
    import pathlib

    from pyannote.audio import Inference, Model
    from pyannote.audio.core.task import Problem, Resolution, Specifications

    # pyannote 3.4's from_pretrained breaks on huggingface_hub 1.x: load the file.
    torch.serialization.add_safe_globals([torch.torch_version.TorchVersion, Problem, Resolution, Specifications])
    ckpt = []
    for base in (HF_CACHE, str(pathlib.Path.home() / ".cache" / "huggingface" / "hub")):
        ckpt = glob.glob(os.path.join(base, f"models--pyannote--{MODEL}", "snapshots", "*", "pytorch_model.bin"))
        if ckpt:
            break
    if not ckpt:
        try:
            from huggingface_hub import snapshot_download

            p = snapshot_download(f"pyannote/{MODEL}")
            ckpt = glob.glob(os.path.join(p, "pytorch_model.bin"))
        except Exception:
            pass
    if not ckpt:
        return None
    dev = torch.device("cuda" if gpu else "cpu")
    inf = Inference(Model.from_pretrained(ckpt[0]), window="whole", device=dev)

    def embed(audio16k):
        wav = torch.from_numpy(np.ascontiguousarray(audio16k)).float()[None]
        v = np.asarray(inf({"waveform": wav, "sample_rate": SR})).reshape(-1)
        return v / np.linalg.norm(v)

    return embed


def cached_embedder(embed, limit=1024):
    """Reuse identical mono 16 kHz samples across a batch with one model.

    Rebuild the cast for each part as usual. Directors can edit references and
    scripts mid-batch, so neither a voice key nor a time span is a cache key.
    Retain only small digests and vectors, never slices of a part's waveform.
    """
    cache = {}

    def cached(audio):
        samples = np.ascontiguousarray(audio, dtype=np.float32)
        key = hashlib.sha256(samples).digest()
        if key not in cache:
            vector = embed(samples)
            if len(cache) >= limit:
                del cache[next(iter(cache))]
            cache[key] = vector
        return cache[key]

    return cached


class PartVectors:
    """The embeddings of spans of one part's separated voices, kept in its
    refs/vectors.json for as long as those voices stay the same. Every check, draft and
    render compares its part with the lines of all the others: decoding those each time
    took a feature's checks longer than anything else, with the GPU held."""

    def __init__(self, embed, name):
        self.embed, self.audio, self.new = embed, None, {}
        seg = load_json(part_dir(name) / "segments.json")
        self.wav = JOBS / seg["job_id"] / "vocals.wav" if seg else None
        if not self.wav or not self.wav.exists():
            self.wav = None
            return
        stat = self.wav.stat()
        self.path = bulk_of(part_dir(name)) / "refs" / "vectors.json"
        self.source = {"model": MODEL, "job": seg["job_id"], "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
        self.kept = self.spans(load_json(self.path))

    def spans(self, stored):
        return stored["spans"] if stored and stored.get("source") == self.source else {}

    def of(self, start, end):
        """The embedding from start to end (seconds), or None without separated voices."""
        if self.wav is None:
            return None
        key = f"{start:.3f}-{end:.3f}"
        if key not in self.kept:
            if self.audio is None:
                from faster_whisper.audio import decode_audio

                self.audio = decode_audio(str(self.wav), sampling_rate=SR)
            vector = self.embed(self.audio[int(start * SR) : int(end * SR)])
            self.kept[key] = self.new[key] = [round(float(x), 6) for x in vector]
        return np.array(self.kept[key], dtype=np.float32)

    def save(self):
        if self.new:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Another tool may have added its own meanwhile.
            merged = lambda stored: {"source": self.source, "spans": {**self.spans(stored), **self.new}}  # noqa: E731
            update_json(self.path, merged, indent=None)


def cast_centroids(embed, keys, exclude=None, per_voice=30):
    """Mean embedding per cast voice, from its reference clips plus every line
    already cast to it in other clips' script.json. The directed parts of a show
    act as a registry that grows with each part (longest lines first, up to
    `per_voice`). A character's extra references (cast.py register) count as the
    character."""
    from faster_whisper.audio import decode_audio

    voices, parts, samples = load_voices(), {}, {}
    base = {k: s.get("register_of", k) for k, s in voices.items()}

    def vector(clip, start, end):
        if isinstance(clip, np.ndarray):
            return embed(clip)
        if clip not in parts:
            parts[clip] = PartVectors(embed, clip)
        return parts[clip].of(start, end)

    wanted = [k for k in voices if base[k] == k and (not keys or k in keys)]
    borrowing = borrowed_casts()
    for key, spec in voices.items():
        if base[key] not in wanted or not spec.get("clips"):
            continue
        items = samples.setdefault(base[key], [])
        # A lender's stems need not exist here. Its joined reference is the
        # exact recording used by the renderer. Count it once, in its own
        # time coordinates, without also counting the original clips.
        if borrowing:
            ref = voice_path(key)
            if ref.parent != voices_dir() and ref.is_file():
                recording = decode_audio(str(ref), sampling_rate=SR)
                items.append((recording, 0, len(recording) / SR))
                continue
        items.extend(voice_clips(spec))
    for name, script in script_files():
        # Another voice's copy of a part (<part>.us) repeats the director's lines.
        if name == exclude or any(s and name.endswith(s) for s in VOICE_SUFFIX.values()):
            continue
        try:
            other = load_json(script, {})
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            # Another part's dialogue supplies optional speaker evidence.
            print(f"Skipping cast samples from unreadable {script}: {exc}", file=sys.stderr)
            continue
        for line in other.get("lines", []):
            who = base.get(line.get("voice"))
            if who in wanted and line["end"] - line["start"] >= 1.0:
                samples.setdefault(who, []).append((name, line["start"], line["end"]))
    cents = {}
    for key, items in samples.items():
        longest = sorted(items, key=lambda s: s[1] - s[2])[:per_voice]
        vecs = [vector(clip, a, b) for clip, a, b in longest if b - a >= 0.5]
        vecs = [v for v in vecs if v is not None]
        if vecs:
            c = np.mean(vecs, axis=0)
            cents[key] = c / np.linalg.norm(c)
            cast_centroids.counts[key] = len(vecs)
    for part in parts.values():
        part.save()
    return cents


cast_centroids.counts = {}


def show_of(name):
    return re.sub(r"-\d+$", "", name)


def show_cast(name):
    """The voices built from this show's own parts: a new show's drafts shouldn't be
    scored against every other show's cast once it has a cast of its own. A job's
    cast is its show's, borrowed voices (an earlier episode's) included."""
    if job_of(base_part(name)):
        part_dir(name)  # makes the part's job the active one
        return set(load_voices())
    return {k for k, s in load_voices().items() if s.get("from") and show_of(s["from"]) == show_of(name)}
