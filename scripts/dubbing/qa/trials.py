"""Run, resume or restore a controlled comparison of short takes."""

import json
import math
import subprocess
import sys
import time
from dataclasses import asdict

from dubbing import PACKAGE, SCRIPTS, core
from dubbing.casting import voicecast
from dubbing.fileops import exclusive_lock
from dubbing.fileops import file_sha256 as sha
from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.qa import lineqa, scoring, trial_store
from dubbing.qa.take_timing import Policy, render_room, safe_end
from dubbing.rendering import generation, lengths


def implementation_hash():
    """Bind a trial to the code that renders, scores and restores its candidates."""
    files = [PACKAGE / "core.py", PACKAGE / "fileops.py", PACKAGE / "cli.py"]
    for domain in ("audio", "casting", "rendering", "runtime"):
        files.extend((PACKAGE / domain).glob("*.py"))
    files.extend(
        PACKAGE / "qa" / name
        for name in (
            "lineqa.py",
            "shorttakes.py",
            "take_timing.py",
            "trials.py",
            "scoring.py",
            "trial_store.py",
        )
    )
    files.extend(SCRIPTS / name for name in ("dub.py", "qa.py"))
    return identity({p.relative_to(SCRIPTS).as_posix(): sha(p) for p in files})


def save_report(folder, action, report):
    save(folder / (action + ".json"), report)
    save(folder / "reports" / f"{time.time_ns()}-{action}.json", report)


def context(name, script, rendered, policy, candidates, seed, indices=None):
    work = core.part_dir(name)
    doc = core.load_json(work / "segments.json")
    references = {}
    for key in sorted({line["voice"] for line in script["lines"]}):
        references[key] = {"spec": voicecast.voice_sig(key), "wav_sha256": sha(voicecast.voice_wav(key))}
    line_references = {}
    voices = voicecast.load_voices()
    source = core.langs(name)[0]
    for line in script["lines"]:
        lid = voicecast.line_id(line, voices)
        reference = rendered.get(lid, {}).get("line_ref")
        if not reference:
            continue
        path = core.bulk_of(work) / "refs" / f"{lid}_{reference}.wav"
        if not path.is_file():
            raise ValueError(f"declared per-line reference is missing: {path}")
        line_references[lid] = {
            "wav_sha256": sha(path),
            "text": f"{voices[line['voice']].get('ref_text', '')} {core.said(line, source)}",
        }
    language_files = sorted((PACKAGE / "languages").glob("*.py"))
    return {
        "script": {k: v for k, v in script.items() if k != "ready"},
        "job": doc["job_id"],
        "language_pair": core.langs(name),
        "source_sha256": sha(core.JOBS / doc["job_id"] / "vocals.wav"),
        "references": references,
        "line_references": line_references,
        "settings": {key: scoring.fixed_settings(value) for key, value in rendered.items()},
        "generation_policy": core.load_json(work / "generate-result.json", {}).get("client", {}).get("policy", {}),
        "policy": asdict(policy),
        "candidates": candidates,
        "seed_base": seed,
        "selected_indices": sorted(indices) if indices is not None else None,
        "implementation_sha256": implementation_hash(),
        "languages_sha256": identity({p.name: sha(p) for p in language_files}),
    }


def trial(
    name,
    indices,
    candidates=3,
    seed=1729,
    apply=False,
    restore=False,
    archive=False,
    control=False,
    apply_control=False,
    control_cost=None,
):
    if candidates not in (2, 3):
        raise ValueError("choose two or three total candidates, including the baseline")
    work = core.part_dir(name)
    with exclusive_lock(work / "shorttakes.lock", wait=False):
        generation.require_settled_generation(work)
        script = core.load_json(work / "script.json")
        if not script or script.get("ready"):
            raise ValueError("trial needs a directed unready part; stop its normal rendering first")
        mode = script.get("render", {})
        if mode.get("voice", "actor") != "actor":
            raise ValueError("shorttakes currently supports actor/OmniVoice only")
        rendered_path = work / "rendered.json"
        rendered = core.load_json(rendered_path, {})
        doc = core.load_json(work / "segments.json")
        producer = core.load_json(work / "generate-result.json", {}).get("client", {})
        generation_policy = producer.get("policy", {})
        if producer.get("job_id") != doc["job_id"] or generation_policy.get("timing") != "concise":
            raise ValueError("trial needs a completed concise baseline with generation-policy provenance")
        if generation_policy.get("engine") != "omnivoice":
            raise ValueError("trial needs an OmniVoice baseline generation policy")
        overflow = generation_policy["overflow"]
        if not isinstance(overflow, (float, int)) or not math.isfinite(overflow) or overflow < 0:
            raise ValueError("invalid baseline overflow policy")
        policy = Policy(overflow_s=overflow)
        target = core.langs(name)[1]
        voices = voicecast.load_voices()
        ids = [voicecast.line_id(line, voices) for line in script["lines"]]
        if not rendered or any(
            not core.take_wav(doc["job_id"], lid, target).exists() or lid not in rendered for lid in ids
        ):
            raise ValueError("trial needs a complete normally rendered baseline")
        if any(ids.count(ids[index]) != 1 for index in indices):
            raise ValueError("selected repeated lines need distinct take fields")
        if any(rendered[ids[index]].get("engine", "omnivoice") != "omnivoice" for index in indices):
            raise ValueError("trial needs OmniVoice baseline takes")
        frozen = context(name, script, rendered, policy, candidates, seed, indices)
        signature = identity(frozen)
        folder = work / "shorttakes" / signature
        save(folder / "context.json", frozen)
        spans = lengths.actor_spans(doc["job_id"], script["lines"])
        stores, eligibility = {}, []
        for index in sorted(indices):
            actor = spans[index]
            if not actor or not 0 < actor[1] - actor[0] <= policy.max_actor_s:
                eligibility.append(
                    {"index": index, "eligible": False, "reason": "source VAD span unavailable or over limit"}
                )
                continue
            eligibility.append({"index": index, "eligible": True, "actor_span": actor})
            lid = ids[index]
            store = trial_store.Store(folder / lid, core.take_wav(doc["job_id"], lid, target), rendered_path, lid)
            store.recover()
            if (control or apply or apply_control or restore) and store.receipt(0) is None:
                raise ValueError("archive the common first baseline before control/apply/restore actions")
            if store.receipt(0) is None and core.load_json(core.bulk_of(work) / "takes" / "kept.json", {}).get(lid):
                raise ValueError("normal QA repair history exists; cannot relabel its result as the common first take")
            store.capture(0, rendered[lid].get("seed"))
            stores[index] = store
        save(folder / "eligibility.json", eligibility)
        if archive or control:
            control_entries = []
            if control:
                selected_ids = {ids[i] for i in stores}
                if any(
                    r["id"] in selected_ids and not r.get("settled") for r in core.load_json(work / "reroll.json", [])
                ):
                    raise ValueError("normal control still has an uncompleted fresh-take request")
                ear = lineqa.Ear()
                heard = core.load_json(work / "heard.json", {})
                for index, store in stores.items():
                    current = core.load_json(rendered_path)[ids[index]]
                    key = f"{ear.tag}:{target}:{lineqa.file_sha(store.wav)}"
                    if key not in heard:
                        raise ValueError("run normal isolated QA before capturing control; this action never loads ASR")
                    entry = store.capture("control", current.get("seed"))
                    if scoring.fixed_settings(entry["settings"]) != scoring.fixed_settings(
                        store.receipt(0)["settings"]
                    ):
                        raise ValueError("control wording/reference/render policy changed")
                    evidence = scoring.measure(
                        store,
                        entry,
                        script["lines"][index],
                        spans[index],
                        safe_end(script, index, policy),
                        policy,
                        target,
                        ear,
                        work / "heard.json",
                        room=render_room(script, index, policy),
                    )
                    control_entries.append({"index": index, "sha256": entry["sha256"], "evidence": evidence})
                if control_cost:
                    costs = core.load_json(control_cost)
                    if costs is None:
                        raise ValueError("control cost manifest does not exist")
                    save(
                        folder / "control-cost.json",
                        {"source": str(control_cost), "sha256": sha(control_cost), "costs": costs},
                    )
            report = {
                "part": name,
                "context": signature,
                "eligibility": eligibility,
                "arm": "control" if control else "common_first_take",
                "control_entries": control_entries,
                "unresolved": any(c["evidence"]["notes"] for c in control_entries),
                "cost_provided": bool(control_cost),
            }
            save_report(folder, "control-report" if control else "baseline-report", report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return report
        if restore:
            for store in stores.values():
                store.restore(0)
        elif not apply and not apply_control:
            for store in stores.values():
                store.restore(0)
            for index, store in stores.items():
                for ordinal in range(1, candidates):
                    candidate_seed = scoring.take_seed(
                        signature, ids[index], ordinal, seed, store.receipt(0).get("seed")
                    )

                    def generate(candidate_seed, metrics, index=index, store=store, ordinal=ordinal):
                        args = [
                            sys.executable,
                            str(core.HERE / "dub.py"),
                            "generate",
                            name,
                            "--only",
                            str(index),
                            "--seed",
                            str(candidate_seed),
                            "--steps",
                            str(store.receipt(0)["settings"]["steps"]),
                            "--effect",
                            store.receipt(0)["settings"]["effect"],
                            "--overflow",
                            str(policy.overflow_s),
                            "--no-export",
                            "--metrics",
                            str(metrics),
                            "--task-outcome",
                            str(metrics.with_name("task-outcome.json")),
                        ]
                        if generation_policy["match_level"]:
                            args.append("--match-level")
                        args += ["--voice-match", generation_policy["voice_match"]]
                        for key in ("fill", "line_ref", "predict_speed"):
                            flag = key.replace("_", "-")
                            args.append("--" + ("" if generation_policy["render_mode"][key] else "no-") + flag)
                        with (store.folder / str(ordinal) / "generation.log").open("w", encoding="utf-8") as log:
                            subprocess.run(args, check=True, stdout=log, stderr=subprocess.STDOUT)

                    store.generate(ordinal, candidate_seed, generate)
        decisions = []
        if apply_control:
            for index, store in stores.items():
                entry = store.receipt("control")
                if not entry:
                    raise ValueError("capture the normal-policy control before --apply-control")
                checked = core.load_json(store.folder / "control" / "evidence.json")
                if not checked or checked.get("sha256") != entry["sha256"]:
                    raise ValueError("control QA evidence is missing or stale")
                decisions.append(
                    {
                        "index": index,
                        "context": signature,
                        "ordinal": "control",
                        "unresolved": bool(checked["notes"]),
                        "sha256": entry["sha256"],
                        "reason": "Explicit installation of archived normal-policy result",
                    }
                )
        elif apply:
            for index, store in stores.items():
                decision = core.load_json(store.folder / "selection.json")
                if not decision or decision.get("context") != signature:
                    raise ValueError("measure candidates before --apply")
                entry = store.receipt(decision["ordinal"])
                if not entry or (not decision["unresolved"] and entry["sha256"] != decision["sha256"]):
                    raise ValueError("selection no longer matches the candidate")
                decisions.append(decision)
        elif not restore:
            ear = lineqa.Ear()
            with scoring.qa_cost(folder, ear):
                for index, store in stores.items():
                    entries = [store.receipt(n) for n in range(candidates)]
                    if any(entry is None for entry in entries):
                        raise ValueError("measure candidates before --apply")
                    evidence = [
                        scoring.measure(
                            store,
                            entry,
                            script["lines"][index],
                            spans[index],
                            safe_end(script, index, policy),
                            policy,
                            target,
                            ear,
                            work / "heard.json",
                            room=render_room(script, index, policy),
                        )
                        for entry in entries
                    ]
                    decision = {"index": index, "context": signature, **scoring.choose(evidence, policy)}
                    save(store.folder / "selection.json", decision)
                    decisions.append(decision)
        # Recheck the frozen source, wording, references and fixed settings before installation.
        now = context(
            name, core.load_json(work / "script.json"), core.load_json(rendered_path), policy, candidates, seed, indices
        )
        if identity(now) != signature:
            raise ValueError("trial inputs changed; candidates kept but installation refused")
        if apply or restore or apply_control:
            state_path = work / "state.json"
            state = core.load_json(state_path, {})
            if state:
                save(state_path, {**state, "stage": "render", "fails": 0})
            if apply or apply_control:
                for decision in decisions:
                    stores[decision["index"]].restore(decision["ordinal"])
        report = {
            "part": name,
            "context": signature,
            "eligibility": eligibility,
            "selections": decisions,
            "applied": apply or apply_control,
            "arm": "control" if apply_control else "trial",
            "restored_baseline": restore,
            "native_batching": "Seeded profiles render serially; no native multi-row batching benefit claimed",
            "listener_preference": "unmeasured",
            "unresolved": any(d["unresolved"] for d in decisions),
        }
        action = (
            "control-apply"
            if apply_control
            else ("trial-apply" if apply else ("baseline-restore" if restore else "trial-report"))
        )
        save_report(folder, action, report)
        save(folder / "report.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return report
