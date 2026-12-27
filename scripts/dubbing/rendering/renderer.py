"""Run synthesis and mixing passes, handle recovery and export the verified result."""

import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import time

import requests

from dubbing import core
from dubbing.audio import ambience
from dubbing.casting import voicecast
from dubbing.casting.voicecast import load_voices, voice_wav
from dubbing.core import HERE, HF_CACHE, load_json, out_dir, part_dir, report_result, save_json
from dubbing.fileops import file_sha256, take_fingerprint
from dubbing.languages import NAMES
from dubbing.rendering import client, lengths, levels, pacing, planning
from dubbing.rendering.generation import GenerationOutcome, UnknownTaskOutcome, require_settled_generation

FILL_PASSES = 2  # re-timing passes after the natural-pace render; a third changed nothing in trials
FRESH_ROLLS = 2  # more tries at a line's first take, or one QA asked for, when it runs past its room
FIRST_FITS = 4  # lines of a first render that may be asked for again before it stops


def cmd_generate(args):
    work = part_dir(args.name)
    path = getattr(args, "task_outcome", None)
    args._generation = None
    if getattr(args, "only", None) is None:
        require_settled_generation(work)
        if path is not None:
            raise ValueError("--task-outcome requires --only")
        return _cmd_generate(args)
    if path is None:
        ticket = GenerationOutcome.prepare(work)
    else:
        active = load_json(work / "shorttakes" / "active-generation.json", {})
        if active.get("path") != str(pathlib.Path(path).resolve()):
            raise UnknownTaskOutcome("Selected child does not own the prepared outcome")
        ticket = active
    generation = args._generation = GenerationOutcome(work, ticket)
    error = None
    try:
        return _cmd_generate(args)
    except BaseException as exception:
        error = exception
        if generation.unknown():
            raise UnknownTaskOutcome(
                f"Backend task outcome unknown; retain evidence and reconcile: {generation.path}"
            ) from exception
        raise
    finally:
        generation.finish(error)


def _cmd_generate(args):
    render = PartRender(args)
    with ambience.render_bed(core.JOBS / render.job_id, render.mode, render.lines):
        done = render.render()
        publication = None
        if not getattr(args, "no_export", False):
            publication = render.export()
        render.save_receipt(done, publication)


class PartRender(planning.RenderPlan):
    """One `generate` of a part. Its passes (the first render, fill's re-timing, the
    re-mix for levels and converted takes) share the part's script and render mode
    and the records of what each cached take was made with. plan() says what a pass
    sends, run() sends it, and render() takes the passes in order."""

    def convert(self, ids):
        """Give every take not converted yet the actor's timbre (audio.py convert, its own environment),
        and convert the engine take of each line queued for it again."""
        from dubbing.rendering import vc

        todo = []
        for line, i in zip(self.lines, ids):
            seg, src = core.take_wav(self.job_id, i, self.tgt), core.take_wav(self.job_id, i, self.tgt, "src")
            if not seg.exists():
                continue
            if self.converted.get(i) != take_fingerprint(seg):
                shutil.copy2(seg, src)
            elif i not in self.reconvert or not src.exists():
                continue
            todo.append({"in": str(src), "target": str(voice_wav(line["voice"])), "out": str(seg), "id": i})
        if not todo:
            return False
        pairs = self.work / "vc-pairs.json"
        save_json(pairs, todo)
        try:
            subprocess.run(
                vc.UV_RUN + ["python", str(HERE / "audio.py"), "convert", "--pairs", str(pairs)],
                check=True,
                env={**os.environ, "HF_HUB_CACHE": HF_CACHE},
            )
        except OSError:  # not found; in WSL, whose PATH has Windows folders it can't search, permission denied
            raise SystemExit("voice conversion needs uv on PATH (see docs/setup/environments.md)")
        for p in todo:
            self.converted[p["id"]] = take_fingerprint(p["out"])
        save_json(self.converted_path, self.converted)
        return True

    def quiet_starts(self, ids):
        """Silence the breath or click some takes begin with (lengths.quiet_start), before
        they are measured and mixed. A converted take was gated already, and a take this
        render didn't select stays as it is. Returns whether a take changed."""
        changed = []
        for index, lid in enumerate(ids):
            wav = core.take_wav(self.job_id, lid, self.tgt)
            if lid in self.protected or not wav.exists() or self.converted.get(lid) == take_fingerprint(wav):
                continue
            if held := lengths.quiet_start(wav):
                changed.append(f"L{index:02d} {held:.2f} s")
        if changed:
            print(f"  faint starts silenced, so these lines begin sooner: {', '.join(changed)}")
        return bool(changed)

    def request(self, segments, ids, regen):
        args = self.args
        body = {
            "segments": segments,
            "segment_ids": ids,
            "language": NAMES[self.tgt],
            "language_code": self.tgt,
            "timing_strategy": args.timing,
            "voice_match": args.voice_match,
            "num_step": args.steps,
        }
        if args.timing == "concise":
            body["overflow_budget_s"] = args.overflow
        if regen is not None:
            body["regen_only"] = regen
        return body

    def level(self, segments, ids):
        """Level each line against the actor, from the takes on disk."""
        for seg, gain in zip(segments, levels.match_gains(self.job_id, self.lines, ids, self.tgt)):
            if gain is not None:
                seg["gain"] = gain

    # ---- sending it ----

    def run(self, body):
        """Send one pass to the backend and wait for it. A selected-only render keeps
        its receipt current around the request and puts back any take it didn't select."""
        args, work, job_id, tgt = self.args, self.work, self.job_id, self.tgt
        started = time.perf_counter()
        generation = args._generation
        request_outcome = None
        if generation is not None:
            generation.preserve(
                [self.rendered_path, work / "script.json", work / "generate-result.json"]
                + [core.take_wav(job_id, lid, tgt, kind) for lid in body["segment_ids"] for kind in ("seg", "src")]
            )
            request_outcome = generation.start_request(body)
        try:
            r = requests.post(f"{client.API}/dub/generate/{job_id}", json=body, timeout=120)
            if r.status_code >= 400:
                raise RuntimeError(f"generate {r.status_code}: {r.text}")
            task_id = r.json()["task_id"]
            if generation is not None:
                generation.task(request_outcome, task_id)
            try:
                result = client.wait_task(task_id, {"done"})
            except client.BackendTaskError as error:
                if generation is not None:
                    generation.terminal(request_outcome, error.event)
                raise
            if generation is not None:
                generation.terminal(request_outcome, result)
            return result
        finally:
            metrics = getattr(args, "_metrics", None)
            if metrics is not None:
                metrics["backend_tasks"].append(
                    {
                        "seconds": time.perf_counter() - started,
                        "regenerated_ids": body.get("regen_only"),
                        "speeds": {i: s.get("speed", 1.0) for i, s in zip(body["segment_ids"], body["segments"])},
                    }
                )
            changed = []
            safe = request_outcome is None or request_outcome["status"] != "unknown"
            for lid, (wav, baseline) in self.protected.items() if safe else ():
                if not wav.exists() or wav.read_bytes() != baseline:
                    # Preserve unexpected output too, but never leave an unselected
                    # take silently changed by the backend's full-regeneration guard.
                    if wav.exists():
                        folder = work / "shorttakes" / "unexpected"
                        folder.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(wav, folder / f"{lid}-{take_fingerprint(wav)}.wav")
                    temp = wav.with_name(wav.name + ".restore.tmp")
                    temp.write_bytes(baseline)
                    temp.replace(wav)
                    changed.append(lid)
            if changed:
                raise RuntimeError(f"backend changed unselected caches; originals restored: {changed}")

    # ---- the passes, in order ----

    def render(self):
        """Render the part with its engine (the one selected before is restored after):
        the first pass and fill's re-timing, the re-mix that keeps a fitting
        publication, then the American voice's conversion and the levels. Returns
        the backend's result for the mix that stands."""
        args = self.args
        prev_engine = client.use_tts_engine(args.engine)
        try:
            if args._generation is not None:
                args._generation.doc["previous_engine"] = prev_engine
                args._generation.save()
            done, ids, synthesized, recovered_adjustment, stopped = self._passes()
            can_remix = not self.forced_regeneration or (
                not args.full and self.only is None and not self.pending_rerolls
            )
            if done is None and recovered_adjustment and can_remix:
                done, ids = self._remix_published()
            if done is None:
                self._report_overflow(stopped)
            return self._convert_and_level(done, ids, synthesized)
        finally:
            if (
                prev_engine
                and prev_engine != args.engine
                and (args._generation is None or not args._generation.unknown())
            ):
                client.use_tts_engine(prev_engine)

    def _passes(self):
        """The first render, then fill's passes while a take still needs re-timing.
        A pass the backend rejected only for one line's re-timing, when that line's
        published take fits, is not counted: it published nothing, and the line keeps
        its published pace. (Lines on quiet, noisy references vary so much from take
        to take that fill's slowing can overshoot on a different line in every pass.)
        A fresh take QA asked for that runs past its room is rolled again, up to
        FRESH_ROLLS times, before the part stops for the director. So is a first take
        that does: one line a few hundredths too long would otherwise throw away every
        take of the part. Both are asked for at the pace their measured length calls for.
        Returns the last result (None: a line doesn't fit), the last plan's ids,
        whether anything was synthesized, whether the last rejected re-timing fell
        back to the pace already published, and where the backend's check stopped."""
        args, mode, job_id, tgt = self.args, self.mode, self.job_id, self.tgt
        done, synthesized, stopped = None, False, None
        self.quieted = False
        last, n = (FILL_PASSES if mode["fill"] else 0), -1
        rolls = 0
        while n < last:
            n += 1
            # An unrelated failed pace adjustment publishes none of this pass,
            # so its requested word re-rolls remain due on the recovery pass.
            segments, ids, settings, regen = self.plan(first=n == 0 or self.pending_rerolls)
            if n and not regen and (done is not None or not self.fitting_paces):
                break  # every take ends on the actor, or is as fast or slow as fill allows
            if args.match_level and self.script:
                self.level(segments, ids)
            self._announce(n, segments, regen)
            t0 = time.time()
            published = False
            recovered_adjustment = roll_again = False
            try:
                done = self.run(self.request(segments, ids, regen))
                published = True
                self.pending_rerolls = False
            except RuntimeError as e:
                if args._generation is not None and args._generation.unknown():
                    raise
                if "dub_timing_overflow" not in str(e) or not self.script:
                    raise
                # Failed attempts publish no takes. Keep the backend's validation
                # detail available when the director repairs the reported line.
                print(f"  timing validation: {e}")
                done = None
                if isinstance(e, client.BackendTaskError):
                    stopped = e.event
                else:
                    match = re.search(r'"segment": (\d+)', str(e))
                    stopped = {"segment": int(match.group(1))} if match else {}
                recovered_adjustment = self._keep_published_pace(e, ids, settings)
                if rolls < FRESH_ROLLS and self._fresh_take_rejected(e, ids):
                    roll_again, rolls = True, rolls + 1
                    pace = self._fresh_take_pace(e, ids, settings)
                    print(
                        f"  L{e.event['segment']:02d}: the fresh take ran past its room; rolling it again"
                        + (f" at {pace:g}" if pace else "")
                    )
                elif pace := self._first_take_pace(e, ids, settings):
                    roll_again = True
                    print(f"  L{e.event['segment']:02d}: the take ran past its room; asking for another at {pace:g}")
            finally:
                # Failed/cancelled attempts leave the last publication intact.
                if args._generation is None or not args._generation.unknown():
                    pacing.record_published_settings(
                        self.rendered,
                        settings,
                        job_id,
                        tgt,
                        t0,
                        regen,
                        published=published,
                        selected={ids[k] for k in self.only} if self.only is not None else None,
                    )
                if settings and (args._generation is None or not args._generation.unknown()):
                    save_json(self.rendered_path, self.rendered)
            print(f"    ({time.time() - t0:.0f} s)")
            synthesized |= regen is None or bool(regen)
            if done is not None:
                self.quieted = self.quiet_starts(ids)
            if done is None:
                if roll_again:
                    last += 1  # like a rejected re-timing below, it published nothing
                    continue
                if recovered_adjustment and last < FILL_PASSES + len(self.lines):
                    # Nothing of this pass was published, and the line whose re-timing
                    # the backend rejected keeps its fitting pace from now on: the pass
                    # doesn't count, so a different line's rejected re-timing in each
                    # pass can't use up the passes before the word re-rolls publish.
                    last += 1
                if not mode["fill"] or n == last or (self.forced_regeneration and not recovered_adjustment):
                    break
                if not any(core.take_wav(job_id, lid, tgt).exists() for lid in ids):
                    print("  no published takes to measure; revise the reported line before retrying")
                    break
                print(
                    "  a line overflows its room; the next fill pass re-times it, or re-rolls it at the fastest speed"
                )
        return done, ids, synthesized, recovered_adjustment, stopped

    def _announce(self, n, segments, regen):
        args, mode = self.args, self.mode
        print(
            f"{'generate' if n == 0 else f'  fill pass {n}:'} {args.name}: {len(segments)} segments "
            f"({len(regen) if regen is not None else len(segments)} to synthesize), "
            f"{args.timing}, {args.voice_match}, {args.steps} steps, {args.effect}, {args.engine}"
            + (
                f", emotion from the original at {args.emo_alpha}"
                if args.engine != "omnivoice" and args.emo_alpha
                else ""
            )
            + (
                f", {sum('ref_audio' in s for s in segments)} lines with their own reference"
                if mode["line_ref"]
                else ""
            )
            + (f", {sum('speed' in s for s in segments)} lines re-timed to the actor" if mode["fill"] else "")
        )

    @staticmethod
    def _rejected_line(e, ids):
        """The id of the one line whose take the backend found too long for its room,
        or None when the error says something else."""
        if not (
            isinstance(e, client.BackendTaskError)
            and e.event.get("type") == "error"
            and e.event.get("error_code") == "dub_timing_overflow"
        ):
            return None
        index = e.event.get("segment")
        if not (type(index) is int and 0 <= index < len(ids)):
            return None
        return ids[index] if e.event.get("segment_id", ids[index]) == ids[index] else None

    def _fresh_take_rejected(self, e, ids):
        """Whether the rejected line is one QA queued for a fresh take. Takes of one
        line differ by a few tenths of a second, so the next roll may well fit."""
        return self.only is None and self.pending_rerolls and self._rejected_line(e, ids) in self.reroll

    def _fresh_take_pace(self, e, ids, settings):
        """The speed to ask of the next roll of a fresh take the backend measured too
        long, so that it isn't left to luck; None (the pace stays) when the director
        set it, or no speed fill allows would bring the line near."""
        lid = self._rejected_line(e, ids)
        if not self.mode["fill"] or self.american or "speed" in self.lines[e.event["segment"]]:
            return None
        pace = pacing.refit_pace(e.event.get("speech_s"), e.event.get("room_s"), settings[lid].get("speed", 1.0))
        if pace is not None:
            self.fresh_paces[lid] = pace
        return pace

    def _first_take_pace(self, e, ids, settings):
        """The speed to ask of a line whose first take the backend measured too long,
        kept for the plans to come; None when there is a take to fall back on, the
        director set the pace, the line had its FRESH_ROLLS more tries, or no speed fill
        allows would bring it near (the text or window has to change)."""
        lid = self._rejected_line(e, ids)
        if (
            lid is None
            or not self.mode["fill"]
            or self.american
            or self.only is not None
            or self.first_tries[lid] >= FRESH_ROLLS
            or len(self.first_paces.keys() - {lid}) >= FIRST_FITS
            or "speed" in self.lines[e.event["segment"]]
            or core.take_wav(self.job_id, lid, self.tgt).exists()
        ):
            return None
        pace = pacing.refit_pace(e.event.get("speech_s"), e.event.get("room_s"), settings[lid].get("speed", 1.0))
        if pace is not None:
            self.first_paces[lid] = pace
            self.first_tries[lid] += 1
        return pace

    def _keep_published_pace(self, e, ids, settings):
        """The backend rejected an automatic re-timing of one line, so that take was
        not published: when the take already published fits at its own pace, keep
        that pace for the passes to come. Returns whether it did."""
        args = self.args
        if not (
            self.mode["fill"]
            and args.timing == "concise"
            and args.engine == "omnivoice"
            and not self.american
            and not args.full
            and self.only is None
        ):
            return False
        lid = self._rejected_line(e, ids)
        if lid is None or lid in self.reroll:
            return False
        index = e.event["segment"]
        if "speed" in self.lines[index]:
            return False
        row = next(r for r in lengths.fit_rows(args.name, args.overflow) if r["i"] == index)
        pace = pacing.fitting_published_pace(settings[lid], self.rendered.get(lid), row)
        if pace is None:
            return False
        self.fitting_paces[lid] = pace
        print(f"  L{index:02d}: keeping fitting published pace {pace:g}; rejected adjustment was not published")
        return True

    def _remix_published(self):
        """A different rejected slowdown can consume each fill pass. Even the last
        rejection gets one cache-only assembly, provided the entire current
        publication still matches and fits. Require a new successful backend
        result; the failed attempt is never success. Returns that result (None
        when the publication can't stand) and the plan's ids."""
        args = self.args
        segments, ids, settings, _ = self.plan(first=False)
        paces = pacing.published_remix_paces(
            ids,
            settings,
            self.rendered,
            lengths.fit_rows(args.name, args.overflow),
            directed={lid for lid, line in zip(ids, self.lines) if "speed" in line},
        )
        if paces is None:
            return None, ids
        self.fitting_paces.update(paces)
        for segment, lid in zip(segments, ids):
            pacing.override_speed(segment, settings[lid], paces[lid])
        if args.match_level:
            self.level(segments, ids)
        print("  fill adjustments exhausted; re-mix the complete fitting publication (no synthesis)")
        t0 = time.time()
        done = self.run(self.request(segments, ids, []))
        pacing.record_published_settings(self.rendered, settings, self.job_id, self.tgt, t0, [], published=True)
        save_json(self.rendered_path, self.rendered)
        return done, ids

    def _report_overflow(self, stopped):
        """VoiceStudio stops at the first overflow; report them all so one
        pass of edits fixes every line."""
        args = self.args
        event = stopped or {}
        index = event.get("segment")
        if type(index) is not int or not 0 <= index < len(self.lines):
            index = None
        print(f"\nVoiceStudio stopped at L{index:02d}" if index is not None else "")
        print("lines that don't fit (clip / window / room with borrowed gap and overflow budget):")
        rows = [row for row in lengths.fit_rows(args.name, args.overflow) if row["flag"] in ("OVER", "tight")]
        for row in rows:
            print(
                f"  L{row['i']:02d} {row['start']:7.2f}  {row['speech']:4.2f}s / {row['window']:4.2f}s "
                f"/ {row['room']:4.2f}s  {row['flag']:5s} {row['text']}"
            )
        # The runner blocks the part on these until its script changes.
        result = {
            "overflow": [
                {k: row[k] for k in ("i", "start", "speech", "window", "room", "text")}
                for row in rows
                if row["flag"] == "OVER"
            ]
        }
        if index is not None:
            line = self.lines[index]
            rejected = {"i": index, "start": line["start"], "text": line["text"]}
            if "speech_s" in event and "room_s" in event:
                rejected.update(speech=event["speech_s"], room=event["room_s"])
                print(f"  rejected take: {rejected['speech']:.2f}s of speech for {rejected['room']:.2f}s available")
            result["timing_overflow"] = rejected
        report_result(**result)
        raise SystemExit("shorten the text or widen the window of each OVER line, then generate again")

    def _convert_and_level(self, done, ids, synthesized):
        """The American voice: now that the takes' timing is settled, give the new ones
        the actor's timbre. VoiceStudio re-mixes the files it finds (the job has rendered).
        Levels are measured on the takes: level the new ones and re-mix (no synthesis)."""
        args, script = self.args, self.script
        voiced = bool(script) and self.american and self.convert(ids)
        if script and (voiced or self.quieted or (args.match_level and synthesized)):
            print(
                "re-mix: "
                + ", ".join(
                    ["converted takes"] * voiced
                    + ["silenced starts"] * self.quieted
                    + ["levels for newly synthesized lines"] * bool(args.match_level and synthesized)
                )
            )
            t0 = time.time()
            segments, ids, _, _ = self.plan(first=False)
            if args.match_level:
                self.level(segments, ids)
            done = self.run(self.request(segments, ids, []))
            print(f"    ({time.time() - t0:.0f} s)")
        return done

    # ---- after the render ----

    def save_receipt(self, done, publication=None):
        """Record how the part was rendered (generate-result.json); the re-rolls
        qa.py lines queued have had their fresh takes."""
        args = self.args
        receipt = {
            **done,
            "client": {
                "job_id": self.job_id,
                "timing": args.timing,
                "wav_kind": "slotted" if args.timing == "strict_slot" else "natural",
                "policy": {
                    "timing": args.timing,
                    "overflow": args.overflow,
                    "match_level": args.match_level,
                    "voice_match": args.voice_match,
                    "engine": args.engine,
                    "render_mode": self.mode,
                },
            },
        }
        if publication:
            receipt["client"]["export"] = publication
        save_json(self.work / "generate-result.json", receipt, indent=2)
        if self.script and self.queued and self.only is None:
            (self.work / "reroll.json").unlink(missing_ok=True)

    def export(self):
        """Download the mixed part (MP4) and its subtitles (SRT) into the dubbed folder."""
        args, job_id, tgt = self.args, self.job_id, self.tgt
        takes = {}
        voices = load_voices()
        for line in self.lines:
            lid = voicecast.line_id(line, voices)
            takes[lid] = file_sha256(core.take_wav(job_id, lid, tgt))
        out = out_dir(self.doc)
        out.mkdir(parents=True, exist_ok=True)
        suffix = f".{args.tag}" if args.tag else ""
        print("export mp4")
        t0 = time.time()
        r = requests.get(
            f"{client.API}/dub/download/{job_id}",
            params={"include_tracks": tgt, "default_track": tgt, "preserve_bg": "true"},
            timeout=1800,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"download {r.status_code}: {r.text[:500]}")
        mp4 = out / f"{args.name}.{tgt}{suffix}.mp4"
        video_sha = hashlib.sha256(r.content).hexdigest()
        mp4.write_bytes(r.content)
        r = requests.get(f"{client.API}/dub/srt/{job_id}", params={"lang": tgt}, timeout=120)
        r.raise_for_status()
        (out / f"{args.name}.{tgt}{suffix}.srt").write_text(r.text, encoding="utf-8")
        print(f"  wrote {mp4} ({time.time() - t0:.0f} s)")
        return {"video_sha256": video_sha, "takes": takes, "order": list(takes)}
