#!/usr/bin/env python3
"""Generate species-tailored bird call & wing-flap sound effects via ElevenLabs or fal.ai
for `/z-stack:bird` (pure Python 3 standard library; also uses `fal_client` if installed).

Examples:
  # Generate both call and takeoff wing-flap MP3s via ElevenLabs (env ELEVENLABS_API_KEY)
  python3 generate_audio.py --provider elevenlabs --species "American crow" \
    --out-call crow_call.mp3 --out-flap crow_flaps.mp3

  # Generate both clips via fal.ai (env FAL_KEY, default elevenlabs/sound-effects/v3)
  python3 generate_audio.py --provider fal --species "American crow" \
    --out-call crow_call.mp3 --out-flap crow_flaps.mp3
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request


def _download(url: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "z-stack-bird/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp, open(out_path, "wb") as fp:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fp.write(chunk)


def _http_json(url: str, headers: dict, payload: dict | None = None, timeout: int = 120) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers)
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {err.code} from {url}: {body}") from err


def generate_elevenlabs_sfx(prompt: str, duration: float, out_path: Path, prompt_influence: float = 0.55) -> None:
    api_key = os.environ.get("ELEVENLABS_API_KEY")
    if not api_key:
        sys.exit(
            "error: ELEVENLABS_API_KEY is not set. "
            "Run `setup_providers.py --install elevenlabs` or export ELEVENLABS_API_KEY."
        )
    payload = {
        "text": prompt,
        "duration_seconds": max(0.5, min(22.0, duration)),
        "prompt_influence": prompt_influence,
    }
    req = urllib.request.Request(
        "https://api.elevenlabs.io/v1/sound-generation",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )
    print(f"[elevenlabs] Generating {duration:.1f}s SFX -> {out_path.name}")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            audio_bytes = resp.read()
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ElevenLabs HTTP {err.code}: {body}") from err
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(audio_bytes)


def _extract_audio_url(obj) -> str | None:
    if isinstance(obj, str) and obj.startswith("http"):
        return obj
    if isinstance(obj, dict):
        for k in ("audio", "audio_file", "sound", "url"):
            if k in obj:
                u = _extract_audio_url(obj[k])
                if u:
                    return u
        for v in obj.values():
            u = _extract_audio_url(v)
            if u:
                return u
    if isinstance(obj, list):
        for item in obj:
            u = _extract_audio_url(item)
            if u:
                return u
    return None


def generate_fal_sfx(prompt: str, duration: float, out_path: Path, model_id: str, prompt_influence: float = 0.55) -> None:
    api_key = os.environ.get("FAL_KEY")
    if not api_key:
        sys.exit("error: FAL_KEY is not set. Run `setup_providers.py --install fal` or export FAL_KEY.")

    if "stable-audio" in model_id:
        payload = {"prompt": prompt, "seconds_total": max(1, int(round(duration)))}
    else:
        payload = {
            "prompt": prompt,
            "duration_seconds": max(0.5, min(22.0, duration)),
            "duration": max(0.5, min(22.0, duration)),
            "prompt_influence": prompt_influence,
        }

    print(f"[fal] Generating {duration:.1f}s SFX via `{model_id}` -> {out_path.name}")
    try:
        import fal_client  # type: ignore

        result = fal_client.subscribe(model_id, arguments=payload, with_logs=True)
    except ImportError:
        headers = {"Authorization": f"Key {api_key}"}
        sub = _http_json(f"https://queue.fal.run/{model_id}", headers, payload)
        status_url = sub.get("status_url")
        resp_url = sub.get("response_url")
        if not status_url or not resp_url:
            raise RuntimeError(f"fal audio queue submission failed: {sub}")
        while True:
            st = _http_json(status_url, headers)
            state = st.get("status", "UNKNOWN")
            print(f"[fal] status={state}")
            if state == "COMPLETED":
                result = _http_json(resp_url, headers)
                break
            if state in ("FAILED", "CANCELLED"):
                raise RuntimeError(f"fal audio generation failed: {st}")
            time.sleep(2)

    url = _extract_audio_url(result)
    if not url:
        raise RuntimeError(f"fal audio completed but no audio URL found: {result}")
    _download(url, out_path)


def default_prompts(species: str) -> tuple[str, str]:
    sp = species.strip()
    call_prompt = (
        f"Realistic solo {sp} vocalizing clearly three separate times with short pauses, "
        "clean dry wildlife field recording, close natural bird call, no background music, no crowd, no wind"
    )
    flap_prompt = (
        f"Close-up realistic solo {sp} explosive takeoff with rapid crisp rhythmic feather wingbeats and wing flaps in clear air, "
        "clean dry wildlife field recording, no music, no voice, no background noise"
    )
    return call_prompt, flap_prompt


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate bird call and wing-flap SFX via ElevenLabs or fal.ai.")
    parser.add_argument("--provider", required=True, choices=("elevenlabs", "fal"))
    parser.add_argument("--species", required=True, help="Bird species name (e.g. 'American crow')")
    parser.add_argument("--out-call", type=Path, default=None, help="Output path for bird call audio (.mp3)")
    parser.add_argument("--out-flap", type=Path, default=None, help="Output path for takeoff/wing-flap audio (.mp3)")
    parser.add_argument("--call-prompt", default=None, help="Optional custom prompt for bird call SFX")
    parser.add_argument("--flap-prompt", default=None, help="Optional custom prompt for wing-flap SFX")
    parser.add_argument("--call-duration", type=float, default=6.0, help="Call clip duration in seconds (default: 6.0)")
    parser.add_argument("--flap-duration", type=float, default=5.5, help="Flap clip duration in seconds (default: 5.5)")
    parser.add_argument("--fal-audio-model", default="elevenlabs/sound-effects/v3", help="fal.ai audio SFX endpoint")
    args = parser.parse_args()

    if not args.out_call and not args.out_flap:
        sys.exit("error: specify at least one of --out-call or --out-flap")

    def_call, def_flap = default_prompts(args.species)
    outputs = {}
    for kind, out_p, prompt, dur in [
        ("call", args.out_call, args.call_prompt or def_call, args.call_duration),
        ("flap", args.out_flap, args.flap_prompt or def_flap, args.flap_duration),
    ]:
        if not out_p:
            continue
        if args.provider == "elevenlabs":
            generate_elevenlabs_sfx(prompt, dur, out_p)
        else:
            generate_fal_sfx(prompt, dur, out_p, args.fal_audio_model)
        outputs[kind] = {"path": str(out_p), "bytes": out_p.stat().st_size}

    print(json.dumps({"provider": args.provider, "species": args.species, "outputs": outputs}, indent=2))


if __name__ == "__main__":
    main()
