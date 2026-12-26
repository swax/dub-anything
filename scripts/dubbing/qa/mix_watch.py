"""Hear each part's finished mix as it becomes final (qa.py transcribe --retry-missing --save).

    scripts/qa.py watch <slug> [--wait [HOURS]]

qa.py lines hears each take alone, so it can't tell when music or a kept voice buries
a line in the mix. Without --wait this hears the parts that are final now and
lists the ones that aren't. With it, run it in the background beside
`dub_anything.py run`: it takes its turns on the GPU and stops when every part is
final and heard, or after HOURS (8). A mix already heard isn't heard again; one
rendered again is. Read the results with qa.py hearings. It changes no script or take.
"""

import argparse
import subprocess
import time

from dubbing import core
from dubbing.languages import LANGUAGES
from dubbing.jobs import directed_script, fingerprints, job_state, job_tools
from dubbing.qa import mix as qa

POLL = 25  # s between looks at the job's state


def final_mixes(job):
    """The parts and voices whose mix is final, as (name, mp4), and the names of the rest."""
    final, rest = [], []
    for part in job_state.parts(job):
        try:
            script = job_state.load_script(part["name"])
        except job_state.ScriptError:
            script = None  # being saved, or broken: the runner reports it
        if script is not None and not script["lines"]:
            continue
        for voice in job["voices"]:
            name = core.voice_part(part["name"], voice)
            state = core.load_json(core.part_dir(name) / "state.json", {})
            if (
                script
                and script.get("ready")
                and fingerprints.is_final(state, directed_script.derived_script(script, voice))
            ):
                mp4 = qa.mix_file(name)
                if mp4.is_file():
                    final.append((name, mp4))
                    continue
            rest.append(name)
    return final, rest


def hear(slug, name):
    """One part's mix through qa.py transcribe, in its own process so the GPU is free between parts."""
    log = core.logs_dir(slug) / f"mix-{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    job_tools.log(f"mix {name} ...")
    with log.open("w", encoding="utf-8") as out:
        status = subprocess.run(
            [job_tools.PY, "scripts/qa.py", "transcribe", name, "--retry-missing", "--save"],
            cwd=core.ROOT,
            env=job_tools.ENV,
            stdout=out,
            stderr=subprocess.STDOUT,
        ).returncode
    if status:
        job_tools.log(f"mix {name} FAILED (exit {status}): see {log}")
        return False
    rows = core.load_json(core.part_dir(name) / "mix.json")["lines"]
    compare = LANGUAGES[core.langs(name)[1]].compare
    again = [r for r in rows if "crop" in r]
    lost = sum(qa.differs(compare, r["text"], r["crop"]) for r in again)
    job_tools.log(f"mix {name} ok: {len(rows)} lines, {len(again)} heard again by themselves, {lost} still differ")
    return True


def watch(job, wait=0.0):
    """Hear every final mix not heard yet, for up to `wait` seconds. Returns the
    names still to become final and the names whose hearing failed."""
    until = time.monotonic() + wait
    shas = {}  # (path, size, mtime) -> hash, so a poll doesn't read every mix again
    failed = {}  # name -> the mix that failed: tried again only once rendered again
    while True:
        final, rest = final_mixes(job)
        heard_one = False
        for name, mp4 in final:
            info = mp4.stat()
            key = (mp4, info.st_size, info.st_mtime_ns)
            if key not in shas:
                shas[key] = qa.file_sha256(mp4)
            if failed.get(name) == shas[key] or qa.saved_hearing(name, shas[key]):
                continue
            heard_one = True
            if hear(job["slug"], name):
                failed.pop(name, None)
            else:
                failed[name] = shas[key]
        if heard_one:
            continue  # the job moved on meanwhile
        if not rest or time.monotonic() >= until:
            return rest, sorted(failed)
        time.sleep(POLL)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--wait", nargs="?", type=float, const=8.0, default=0.0, metavar="HOURS")
    args = ap.parse_args()
    job = job_state.load_job(args.slug)
    if directed_script.subtitles_only(job):
        ap.error("a subtitles-only job has no mixes")
    if not job_state.parts(job):
        ap.error(f"{args.slug} isn't split yet")
    rest, failed = watch(job, args.wait * 3600)
    if rest:
        print(f"not final yet: {' '.join(rest)}")
    if failed:
        raise SystemExit(f"not heard: {' '.join(failed)}")
    print("every final mix is heard: scripts/qa.py hearings <part> ... shows what differs")
