"""Register cast voices and cache ordinary or seeded profiles for one pass."""

import hashlib
import json
from functools import cache

import requests

from dubbing.casting.voicecast import load_voices, voice_home, voice_sig, voice_wav
from dubbing.core import active_job, load_json, profiles_file, save_json
from dubbing.fileops import file_sha256
from dubbing.rendering import client


def ensure_voice(key):
    """Resolve a voice key from the job's voices.json to a profile id, building a
    VoiceStudio voice profile from hand-picked clean clips when needed."""
    voices = load_voices()
    spec = voices[key]
    if "profile" in spec:
        return spec["profile"]
    sig = voice_sig(key, voices)
    cache_path = profiles_file()
    cache = load_json(cache_path, {})
    old = cache.get(key)
    if old and old["sig"] == sig and client.backend_get(f"/profiles/{old['id']}").ok:
        return old["id"]
    lender = voice_home(key)
    if lender != cache_path.parent:
        # A borrowed voice: the profile its own job uploaded serves, while it is still there.
        lent = load_json(lender / "profiles.json", {}).get(key)
        if lent and lent.get("sig") == sig and client.backend_get(f"/profiles/{lent['id']}").ok:
            return lent["id"]

    ref = voice_wav(key, rebuild=True)
    with open(ref, "rb") as f:
        r = requests.post(
            f"{client.API}/profiles",
            files={"ref_audio": (ref.name, f, "audio/wav")},
            data={"name": f"dub-{active_job() or 'work'}-{key}", "ref_text": spec.get("ref_text", "")},
            timeout=300,
        )
    if r.status_code >= 400:
        raise RuntimeError(f"create profile {key}: {r.status_code} {r.text[:300]}")
    pid = r.json()["id"]
    if old:
        requests.delete(f"{client.API}/profiles/{old['id']}", timeout=30)
    cache[key] = {"id": pid, "sig": sig}
    save_json(cache_path, cache, indent=2)
    print(f"  voice {key}: profile {pid} ({len(spec['clips'])} clips)")
    return pid


def seeded_voice(work, key, seed):
    """Private clone profile: the dub API honors profile seeds for OmniVoice too.

    Per-segment seeds are not honored by every engine. Never mutate an existing
    profile to work around that: upload the identical reference with a stored seed.
    Old profiles and their receipts remain available for restoring earlier takes.
    """
    spec = load_voices()[key]
    if "clips" not in spec:
        raise ValueError("seeded candidates require an actor voice with explicit reference clips")
    ref = voice_wav(key)
    text = spec.get("ref_text", "")
    if not text.strip():
        raise ValueError("seeded clone needs an explicit reference transcript")
    identity = {
        "voice": voice_sig(key),
        "audio_sha256": file_sha256(ref),
        "text": text,
        "seed": seed,
    }
    sig = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    path = work / "shorttakes" / "profiles.json"
    cache = load_json(path, {})
    old = cache.get(sig)
    if old:
        response = client.backend_get(f"/profiles/{old['id']}")
        if response.ok and response.json().get("seed") == seed and response.json().get("ref_text") == text:
            return old["id"]
    with ref.open("rb") as stream:
        response = requests.post(
            f"{client.API}/profiles",
            files={"ref_audio": (ref.name, stream, "audio/wav")},
            data={"name": f"dub-candidate-{key}-{seed}", "ref_text": text, "seed": seed},
            timeout=300,
        )
    response.raise_for_status()
    profile = response.json()
    if profile.get("seed") != seed or profile.get("ref_text") != text:
        raise RuntimeError("backend did not persist the requested seed/reference transcript")
    cache[sig] = {**identity, "id": profile["id"], "transport": "clone_profile_seed"}
    save_json(path, cache)
    return profile["id"]


def pass_profiles(work):
    """Resolve each profile once per pass. A later pass rechecks the backend and cast."""

    @cache
    def profile(key, seed):
        return ensure_voice(key) if seed is None else seeded_voice(work, key, seed)

    return profile
