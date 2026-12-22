"""Freeze sample membership and collect independent readings of the archived audio."""

import subprocess
import time
from pathlib import Path

from dubbing import core
from dubbing.fileops import exclusive_lock
from dubbing.fileops import file_sha256 as sha
from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.languages import LANGUAGES
from dubbing.qa import dialogue, observations


def balanced_passes(items, count, relax=False):
    """Round-robin speakers with a declared cap, explicitly relaxed only if sparse."""
    groups = {}
    for item in items:
        groups.setdefault(item["context"]["line"]["voice"], []).append(item)
    selected = []
    picked = {key: 0 for key in groups}
    while len(selected) < count and any(groups.values()):
        added = False
        for key, rows in groups.items():
            if rows and len(selected) < count and (relax or picked[key] < 2):
                selected.append(rows.pop(0))
                picked[key] += 1
                added = True
        if not added:
            break
    return selected


def enroll(folder, freeze=False, allow_incomplete=False):
    """Freeze first flags and stratified passes in source order before secondary hearing."""
    folder = Path(folder)
    with exclusive_lock(folder / "writer.lock"):
        existing = observations.load(folder / "enrollment.json")
        if existing:
            if (
                identity({k: v for k, v in existing.items() if k != "enrollment_sha256"})
                != existing["enrollment_sha256"]
            ):
                raise ValueError("frozen enrollment changed")
            return existing
        protocol = observations.load(folder / "protocol.json")
        if protocol != {**observations.PROTOCOL, "protocol_sha256": identity(observations.PROTOCOL)}:
            raise ValueError("missing or mismatched declared protocol")
        first = {}
        for oid in observations.load(folder / "index.json", []):
            item = observations.read_observation(folder, oid)
            # Later repaired takes/wording cannot replace the first enrolled
            # occurrence; amendments remain in observations and control receipts.
            first.setdefault(item["occurrence_id"], item)
        items = sorted(first.values(), key=lambda x: (x["context"]["part"], x["context"]["index"]))
        flags = [x for x in items if x["comparison"]["notes"]][: observations.PROTOCOL["flags"]]
        passing = [x for x in items if not x["comparison"]["notes"] and x["source_speech_seconds"] is not None]
        short_pool = [x for x in passing if x["source_speech_seconds"] <= observations.PROTOCOL["short_source_s"]]
        long_pool = [x for x in passing if x["source_speech_seconds"] > observations.PROTOCOL["short_source_s"]]
        short = balanced_passes(short_pool, observations.PROTOCOL["passing_short"])
        longer = balanced_passes(long_pool, observations.PROTOCOL["passing_long"])
        relaxed = []
        if freeze and allow_incomplete:
            for name, pool, selected, target in (
                ("passing_short", short_pool, short, 6),
                ("passing_long", long_pool, longer, 6),
            ):
                if len(selected) < target:
                    expanded = balanced_passes(pool, target, relax=True)
                    if len(expanded) > len(selected):
                        selected[:] = expanded
                        relaxed.append(name)
        counts = {"flagged": len(flags), "passing_short": len(short), "passing_long": len(longer)}
        complete = counts == {"flagged": 12, "passing_short": 6, "passing_long": 6}
        if freeze and not complete and not allow_incomplete:
            raise ValueError(
                f"sample incomplete: {counts}; finish primary QA or explicitly freeze actual sparse counts"
            )
        selected = flags + short + longer
        blind = flags[:4] + short[:1] + longer[:1]
        result = {
            "protocol": protocol,
            "counts": counts,
            "complete": complete,
            "frozen": freeze,
            "observations": [x["observation_id"] for x in selected],
            "blind_observations": [x["observation_id"] for x in blind],
            "observed_occurrences": len(items),
            "speaker_cap_relaxed": relaxed,
            "missing_source_speech_spans": sum(x["source_speech_seconds"] is None for x in items),
        }
        result["enrollment_sha256"] = identity(result)
        if freeze:
            save(folder / "enrollment.json", result)
        return result


def audit_inputs(folder, item):
    """Materialize immutable isolated and contextual crops for the frozen baseline."""
    folder = Path(folder)
    result = {"isolated": item["inputs"]["audio"]}
    if not item.get("mix"):
        return result
    mix = item["mix"]
    if sha(folder / mix["path"]) != mix["sha256"]:
        raise ValueError("archived contextual mix changed")
    line = item["context"]["line"]
    crop = {
        "source_sha256": mix["sha256"],
        "start": max(0, line["start"] - 2),
        "end": line["end"] + 2,
        "sample_rate": 16000,
        "channels": 1,
    }
    path = folder / "crops" / (identity(crop) + ".wav")
    receipt_path = path.with_suffix(".json")
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(crop["start"]), "-i", str(folder / mix["path"]),
                        "-t", str(crop["end"] - crop["start"]), "-map", "0:a:0", "-ac", "1", "-ar", "16000", str(path)], check=True)  # fmt: skip
        save(receipt_path, {"sha256": sha(path), "crop": crop})
    receipt = observations.load(receipt_path)
    if receipt is None or receipt["crop"] != crop or receipt["sha256"] != sha(path):
        raise ValueError("contextual crop or its receipt changed")
    result["contextual"] = {"path": path.relative_to(folder).as_posix(), **receipt}
    return result


class Reader:
    """Lazy unprompted CPU secondary reader; no TTS backend is contacted."""

    def __init__(self, kind, lang):
        self.kind, self.lang, self.model = kind, lang, None
        self.load_s, self.hear_s = 0.0, 0.0
        if kind == "whisper":
            self.repo = "Systran/faster-whisper-large-v3"
            self.settings = {"device": "cpu", "compute_type": "int8", **observations.DECODING}
        else:
            self.repo = LANGUAGES[lang].SECOND_OPINIONS[kind]
            self.settings = {
                "device": "cpu",
                "family": kind,
                "expected_text_prompt": None,
                "sample_rate": 16000,
                "threads": 8,
            }
        from huggingface_hub import snapshot_download

        # Local-only resolution does not download models just to calculate a key.
        # The normal second-opinion setup caches only runtime assets. Newer hub
        # clients reject an unfiltered partial snapshot even when those assets
        # are present, so request the same required subset when resolving it.
        assets = {
            "sensevoice": ["model.int8.onnx", "tokens.txt"],
            "parakeet": ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"],
            "whisper": ["model.bin", "config.json", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"],
        }[kind]
        self.snapshot = Path(
            snapshot_download(
                self.repo, cache_dir=core.default_cache_dir(), allow_patterns=assets, local_files_only=True
            )
        )
        self.binding = {
            "model": self.repo,
            "revision": self.snapshot.name,
            "settings": self.settings,
            "runtime_version": observations.package_version("faster-whisper" if kind == "whisper" else "sherpa-onnx"),
        }

    def __call__(self, audio):
        """Hear only the audio; the intended text is never passed to the reader."""
        if self.model is None:
            started = time.perf_counter()
            if self.kind == "whisper":
                core.whisper_setup()
                from dubbing.audio.whisper_safe import WhisperModel

                self.model = WhisperModel(str(self.snapshot), device="cpu", compute_type="int8")
            else:
                import sherpa_onnx

                # Use the resolved immutable snapshot directly; resolving main a
                # second time could silently load other weights under this key.
                if self.kind == "sensevoice":
                    self.model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                        model=str(self.snapshot / "model.int8.onnx"),
                        tokens=str(self.snapshot / "tokens.txt"),
                        num_threads=8,
                        language=self.lang,
                        use_itn=True,
                    )
                else:
                    self.model = sherpa_onnx.OfflineRecognizer.from_transducer(
                        encoder=str(self.snapshot / "encoder.int8.onnx"),
                        decoder=str(self.snapshot / "decoder.int8.onnx"),
                        joiner=str(self.snapshot / "joiner.int8.onnx"),
                        tokens=str(self.snapshot / "tokens.txt"),
                        num_threads=8,
                        sample_rate=16000,
                        feature_dim=128,
                        model_type="nemo_transducer",
                        decoding_method="greedy_search",
                    )
            self.load_s += time.perf_counter() - started
        started = time.perf_counter()
        if self.kind == "whisper":
            rows, _ = self.model.transcribe(
                str(audio),
                language=self.lang,
                **{k: v for k, v in observations.DECODING.items() if k != "initial_prompt"},
            )
            text = LANGUAGES[self.lang].JOIN.join(r.text.strip() for r in rows)
        else:
            import numpy as np
            import soundfile as sf
            from scipy.signal import resample_poly

            data, rate = sf.read(audio, dtype="float32", always_2d=True)
            samples = data.mean(axis=1)
            if rate != 16000:
                samples = resample_poly(samples, 16000, rate).astype(np.float32)
            stream = self.model.create_stream()
            stream.accept_waveform(16000, samples)
            self.model.decode_stream(stream)
            text = stream.result.text
        self.hear_s += time.perf_counter() - started
        return text


def hear_sample(folder, reader_factory, kind):
    """Run at most one cached hearing per frozen input/model/settings binding."""
    folder = Path(folder)
    enrolled = enroll(folder)
    if not enrolled.get("frozen"):
        raise ValueError("freeze enrollment before secondary checks")
    readers, results = {}, []
    for oid in enrolled["observations"]:
        item = observations.read_observation(folder, oid)
        lang = item["context"]["target_lang"]
        if lang not in readers:
            readers[lang] = reader_factory(kind, lang)
        reader = readers[lang]
        for crop_kind, audio in audit_inputs(folder, item).items():
            binding = {"audio_sha256": audio["sha256"], "reader": reader.binding, "language": lang}
            hearing_key = identity(binding)
            path = folder / "hearings" / (hearing_key + ".json")
            receipt = observations.load(path)
            cached = receipt is not None
            if receipt is None:
                got = reader(folder / audio["path"])
                receipt = {"binding": binding, "raw_hearing": got}
                receipt["receipt_sha256"] = identity(receipt)
                save(path, receipt)
            elif receipt["binding"] != binding or receipt["receipt_sha256"] != identity(
                {k: v for k, v in receipt.items() if k != "receipt_sha256"}
            ):
                raise ValueError("hearing cache binding changed")
            # A waveform hearing can be reused; a comparison/review stays bound
            # to this occurrence, expected wording and context.
            record = {
                "observation_id": oid,
                "context_sha256": item["inputs"]["context_sha256"],
                "crop_kind": crop_kind,
                "audio": audio,
                "hearing_key": hearing_key,
                "hearing": receipt,
                "cache_hit": cached,
                "comparison_scope": "isolated target"
                if crop_kind == "isolated"
                else "whole context, including neighboring speech; director localizes target",
                "comparison": dialogue.comparison(item["context"]["line"]["text"], receipt["raw_hearing"], lang),
            }
            record["evidence_sha256"] = identity({k: v for k, v in record.items() if k != "cache_hit"})
            save(folder / "secondary" / oid / (identity([crop_kind, reader.binding]) + ".json"), record)
            results.append(record)
    cost = {
        "reader": kind,
        "model_load_s": sum(r.load_s for r in readers.values()),
        "hearing_s": sum(r.hear_s for r in readers.values()),
        "cache_hits": sum(x["cache_hit"] for x in results),
        "checks": len(results),
        "queue_wait_s": 0.0,
        "active_gpu_compute_s": None,
        "note": "CPU audit; action wall time is not active GPU compute",
    }
    save(folder / "costs" / f"{time.time_ns()}-{kind}.json", cost)
    return cost
