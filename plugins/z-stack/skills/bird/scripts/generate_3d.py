#!/usr/bin/env python3
"""Zero-dependency multiview-to-3D CLI client for /z-stack:bird.

Converts 4 aligned orthographic turnaround PNGs (front, left, back, right) into a
textured `.glb` mesh via:
  - Tripo AI (`--provider tripo`, env `TRIPO_API_KEY`)
  - Meshy AI (`--provider meshy`, env `MESHY_API_KEY`)
  - fal.ai   (`--provider fal`,   env `FAL_KEY`, default `tripo3d/h3.1/multiview-to-3d`)

Uses Python 3 standard library only (urllib/json/base64), and automatically leverages
`fal_client` if installed for large-file uploads on fal.ai.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import uuid


def _http_json(url: str, headers: dict, payload: dict | None = None, method: str | None = None, timeout: int = 120) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers)
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {err.code} from {url}: {body}") from err


def _download(url: str, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "z-stack-bird/1.0"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(out_path, "wb") as fp:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fp.write(chunk)


def _to_data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


# ---------------------------------------------------------------------------
# 1. Tripo AI (v2 OpenAPI: upload/sts -> multiview_to_model [front,left,back,right])
# ---------------------------------------------------------------------------
def _tripo_upload(path: Path, api_key: str) -> str:
    boundary = f"----zstackbird{uuid.uuid4().hex}"
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode("utf-8") + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(
        "https://api.tripo3d.ai/v2/openapi/upload/sts",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    data = res.get("data") or {}
    token = data.get("image_token") or data.get("file_token")
    if not token:
        raise RuntimeError(f"Tripo upload failed for {path}: {res}")
    return token


def generate_tripo(views: dict[str, Path], out_path: Path, model_version: str) -> None:
    api_key = os.environ.get("TRIPO_API_KEY")
    if not api_key:
        sys.exit("error: TRIPO_API_KEY is not set. Run `setup_providers.py --install tripo` or export TRIPO_API_KEY.")

    headers = {"Authorization": f"Bearer {api_key}"}
    # Tripo strictly requires [front, left, back, right] order
    ordered = ["front", "left", "back", "right"]
    files_payload = []
    for k in ordered:
        print(f"[tripo] Uploading {k}: {views[k].name}")
        tok = _tripo_upload(views[k], api_key)
        ext = views[k].suffix.lstrip(".").lower() or "png"
        files_payload.append({"type": ext, "file_token": tok})

    payload = {
        "type": "multiview_to_model",
        "model_version": model_version,
        "files": files_payload,
        "texture": True,
        "pbr": True,
    }
    res = _http_json("https://api.tripo3d.ai/v2/openapi/task", headers, payload)
    if res.get("code") != 0:
        raise RuntimeError(f"Tripo task creation failed: {res}")
    task_id = res["data"]["task_id"]
    print(f"[tripo] Task {task_id} submitted; polling...")

    while True:
        poll = _http_json(f"https://api.tripo3d.ai/v2/openapi/task/{task_id}", headers)
        info = poll.get("data") or {}
        status = info.get("status", "unknown")
        print(f"[tripo] status={status} progress={info.get('progress', 0)}%")
        if status == "success":
            out = info.get("output") or {}
            pbr = out.get("pbr_model")
            model_url = (pbr.get("url") if isinstance(pbr, dict) else pbr) or out.get("model") or out.get("model_url")
            if not model_url:
                raise RuntimeError(f"Tripo task succeeded but no model URL found: {info}")
            print(f"[tripo] Downloading GLB -> {out_path}")
            _download(model_url, out_path)
            return
        if status in ("failed", "cancelled", "unknown"):
            raise RuntimeError(f"Tripo task ended with status={status}: {info}")
        time.sleep(4)


# ---------------------------------------------------------------------------
# 2. Meshy AI (v1 REST: multi-image-to-3d)
# ---------------------------------------------------------------------------
def generate_meshy(views: dict[str, Path], out_path: Path, polycount: int) -> None:
    api_key = os.environ.get("MESHY_API_KEY")
    if not api_key:
        sys.exit("error: MESHY_API_KEY is not set. Run `setup_providers.py --install meshy` or export MESHY_API_KEY.")

    headers = {"Authorization": f"Bearer {api_key}"}
    images = [_to_data_uri(views[k]) for k in ("front", "left", "back", "right")]
    payload = {
        "image_urls": images,
        "should_texture": True,
        "enable_pbr": True,
        "should_remesh": True,
        "target_polycount": polycount,
    }
    res = _http_json("https://api.meshy.ai/openapi/v1/multi-image-to-3d", headers, payload)
    task_id = res.get("result") or res.get("id")
    if not task_id:
        raise RuntimeError(f"Meshy task creation failed: {res}")
    print(f"[meshy] Task {task_id} submitted; polling...")

    while True:
        info = _http_json(f"https://api.meshy.ai/openapi/v1/multi-image-to-3d/{task_id}", headers)
        status = info.get("status", "UNKNOWN")
        print(f"[meshy] status={status} progress={info.get('progress', 0)}%")
        if status == "SUCCEEDED":
            model_urls = info.get("model_urls") or {}
            glb_url = model_urls.get("glb")
            if not glb_url:
                raise RuntimeError(f"Meshy task succeeded but no GLB URL found: {info}")
            print(f"[meshy] Downloading GLB -> {out_path}")
            _download(glb_url, out_path)
            return
        if status in ("FAILED", "EXPIRED", "CANCELED"):
            raise RuntimeError(f"Meshy task failed: {info}")
        time.sleep(5)


# ---------------------------------------------------------------------------
# 3. fal.ai (queue.fal.run multiview-to-3d — Tripo3D H3.1, Hunyuan3D, or Meshy)
# ---------------------------------------------------------------------------
def _extract_glb_url(obj) -> str | None:
    if isinstance(obj, str) and (".glb" in obj.lower() or obj.startswith("http")):
        return obj
    if isinstance(obj, dict):
        for k in ("model_mesh", "pbr_model", "base_model", "glb", "model_glb", "mesh", "url"):
            if k in obj:
                u = _extract_glb_url(obj[k])
                if u:
                    return u
        for v in obj.values():
            u = _extract_glb_url(v)
            if u and ".glb" in u.lower():
                return u
    if isinstance(obj, list):
        for item in obj:
            u = _extract_glb_url(item)
            if u:
                return u
    return None


def generate_fal(views: dict[str, Path], out_path: Path, fal_model: str) -> None:
    api_key = os.environ.get("FAL_KEY")
    if not api_key:
        sys.exit("error: FAL_KEY is not set. Run `setup_providers.py --install fal` or export FAL_KEY.")

    # Use fal_client if installed (handles CDN file uploads cleanly); fall back to stdlib data URIs
    try:
        import fal_client  # type: ignore

        print(f"[fal] Uploading 4 views via fal_client -> {fal_model}")
        urls = {k: fal_client.upload_file(str(views[k])) for k in ("front", "left", "back", "right")}
        if "meshy" in fal_model:
            args = {"image_urls": [urls["front"], urls["left"], urls["back"], urls["right"]], "enable_pbr": True}
        else:
            args = {
                "front_image_url": urls["front"],
                "left_image_url": urls["left"],
                "back_image_url": urls["back"],
                "right_image_url": urls["right"],
            }
        result = fal_client.subscribe(fal_model, arguments=args, with_logs=True)
    except ImportError:
        headers = {"Authorization": f"Key {api_key}"}
        uris = {k: _to_data_uri(views[k]) for k in ("front", "left", "back", "right")}
        if "meshy" in fal_model:
            payload = {"image_urls": [uris["front"], uris["left"], uris["back"], uris["right"]], "enable_pbr": True}
        else:
            payload = {
                "front_image_url": uris["front"],
                "left_image_url": uris["left"],
                "back_image_url": uris["back"],
                "right_image_url": uris["right"],
            }
        sub = _http_json(f"https://queue.fal.run/{fal_model}", headers, payload)
        status_url = sub.get("status_url")
        resp_url = sub.get("response_url")
        if not status_url or not resp_url:
            raise RuntimeError(f"fal queue submission failed: {sub}")
        print(f"[fal] Request {sub.get('request_id')} queued; polling...")
        while True:
            st = _http_json(status_url, headers)
            state = st.get("status", "UNKNOWN")
            print(f"[fal] status={state}")
            if state == "COMPLETED":
                result = _http_json(resp_url, headers)
                break
            if state in ("FAILED", "CANCELLED"):
                raise RuntimeError(f"fal request failed: {st}")
            time.sleep(4)

    glb_url = _extract_glb_url(result)
    if not glb_url:
        raise RuntimeError(f"fal request completed but no GLB URL found in response: {result}")
    print(f"[fal] Downloading GLB -> {out_path}")
    _download(glb_url, out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a 3D GLB from 4 turnaround views via Tripo, Meshy, or fal.ai.")
    parser.add_argument("--provider", required=True, choices=("tripo", "meshy", "fal"))
    parser.add_argument("--front", required=True, type=Path)
    parser.add_argument("--left", required=True, type=Path)
    parser.add_argument("--back", required=True, type=Path)
    parser.add_argument("--right", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Output .glb path")
    parser.add_argument("--tripo-version", default="v3.1-20260211", help="Tripo model version (default: v3.1-20260211)")
    parser.add_argument("--meshy-polycount", type=int, default=80000, help="Meshy target polycount (default: 80000)")
    parser.add_argument("--fal-model", default="tripo3d/h3.1/multiview-to-3d", help="fal.ai multiview model endpoint")
    args = parser.parse_args()

    views = {"front": args.front, "left": args.left, "back": args.back, "right": args.right}
    for k, p in views.items():
        if not p.is_file():
            sys.exit(f"error: missing {k} image: {p}")

    if args.provider == "tripo":
        generate_tripo(views, args.out, args.tripo_version)
    elif args.provider == "meshy":
        generate_meshy(views, args.out, args.meshy_polycount)
    elif args.provider == "fal":
        generate_fal(views, args.out, args.fal_model)

    size_mb = args.out.stat().st_size / (1024 * 1024)
    print(json.dumps({"provider": args.provider, "output": str(args.out), "size_mb": round(size_mb, 2)}, indent=2))


if __name__ == "__main__":
    main()
