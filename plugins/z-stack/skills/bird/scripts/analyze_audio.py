#!/usr/bin/env python3
"""Optional audio waveform analyzer for /z-stack:bird.

Extracts:
  - Per-frame (24 fps) RMS volume and FFT spectral pitch centroid from a bird call/coo clip
    (drives wide/narrow articulated beak gape and throat puffing).
  - Crisp wing-clap transient peak timestamps & normalized amplitudes from a takeoff/flap clip
    (locks fast 9-11 Hz takeoff wingbeats directly to acoustic wing-clap peaks).

Uses Python standard library (`wave`, `struct`, `math`, `subprocess`); decodes `.mp3`/`.m4a`
via macOS built-in `afconvert` or `ffmpeg` if installed.
"""

from __future__ import annotations

import argparse
import cmath
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import wave


def decode_to_mono_wav(src: Path, tmp_dir: Path) -> Path:
    if src.suffix.lower() == ".wav":
        return src
    dst = tmp_dir / f"{src.stem}_mono16k.wav"
    if shutil.which("afconvert"):
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(src), str(dst)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return dst
    if shutil.which("ffmpeg"):
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(dst)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return dst
    sys.exit(f"error: cannot decode {src.suffix} without `afconvert` (macOS) or `ffmpeg`. Supply a .wav file instead.")


def read_wav_mono(path: Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if sw != 2:
        sys.exit(f"error: expected 16-bit PCM WAV, got {sw * 8}-bit ({path})")
    vals = struct.unpack(f"<{n * ch}h", raw)
    if ch == 1:
        samples = [v / 32768.0 for v in vals]
    else:
        samples = [sum(vals[i:i + ch]) / (ch * 32768.0) for i in range(0, len(vals), ch)]
    return samples, sr


def fft_radix2(x: list[complex]) -> list[complex]:
    n = len(x)
    if n <= 1:
        return x
    even = fft_radix2(x[0::2])
    odd = fft_radix2(x[1::2])
    factor = -2j * math.pi / n
    out = [0j] * n
    half = n // 2
    for k in range(half):
        t = cmath.exp(factor * k) * odd[k]
        out[k] = even[k] + t
        out[k + half] = even[k] - t
    return out


def analyze_call(wav_path: Path, fps: float = 24.0, max_frames: int = 160) -> tuple[list[dict], float]:
    samples, sr = read_wav_mono(wav_path)
    win = 1024
    hann = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (win - 1))) for i in range(win)]
    frames = []
    max_rms = 1e-6
    n_total = len(samples)
    total_f = min(max_frames, int(math.ceil((n_total / sr) * fps)))
    for f in range(1, total_f + 1):
        c_idx = int(((f - 0.5) / fps) * sr)
        s0 = max(0, min(n_total - win, c_idx - win // 2))
        seg = samples[s0:s0 + win]
        if len(seg) < win:
            seg = seg + [0.0] * (win - len(seg))
        rms = math.sqrt(sum(v * v for v in seg) / win)
        max_rms = max(max_rms, rms)
        spec = fft_radix2([complex(seg[i] * hann[i], 0.0) for i in range(win)])
        num, den = 0.0, 1e-9
        for k in range(1, win // 2):
            freq = k * sr / win
            if 150.0 <= freq <= 3000.0:
                mag = abs(spec[k])
                num += freq * mag
                den += mag
        centroid = num / den
        frames.append({"frame": f, "rms": round(rms, 6), "centroid": round(centroid, 1)})
    return frames, round(max_rms, 6)


def analyze_flaps(wav_path: Path) -> list[dict]:
    samples, sr = read_wav_mono(wav_path)
    hop = max(1, int(sr * 0.005))  # 5 ms envelope hop
    win = max(1, int(sr * 0.020))  # 20 ms RMS window
    env = []
    times = []
    for i in range(0, len(samples) - win, hop):
        seg = samples[i:i + win]
        env.append(math.sqrt(sum(v * v for v in seg) / win))
        times.append((i + win * 0.5) / sr)
    if not env:
        return []
    peak_max = max(env) or 1e-6
    thresh = peak_max * 0.22
    min_gap = 0.075  # <= 13.3 Hz max avian wingbeat
    peaks = []
    last_t = -1.0
    for i in range(1, len(env) - 1):
        if env[i] >= thresh and env[i] >= env[i - 1] and env[i] >= env[i + 1]:
            t = times[i]
            if t - last_t >= min_gap:
                peaks.append({"t_sfx": round(t, 4), "amp": round(env[i] / peak_max, 4)})
                last_t = t
    return peaks


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze bird call & wing-flap audio for /z-stack:bird.")
    parser.add_argument("--coo", type=Path, default=None, help="Bird call/coo audio (.mp3/.wav)")
    parser.add_argument("--flap", type=Path, default=None, help="Wing-flap/takeoff audio (.mp3/.wav)")
    parser.add_argument("--out", required=True, type=Path, help="Output audio_analysis.json path")
    args = parser.parse_args()

    out_data = {"coo_max_rms": 0.05, "coo_frames": [], "takeoff_peaks": []}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        if args.coo and args.coo.is_file():
            wav = decode_to_mono_wav(args.coo, tmp)
            frames, max_rms = analyze_call(wav)
            out_data["coo_frames"] = frames
            out_data["coo_max_rms"] = max_rms
        if args.flap and args.flap.is_file():
            wav = decode_to_mono_wav(args.flap, tmp)
            out_data["takeoff_peaks"] = analyze_flaps(wav)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out_data, indent=2), encoding="utf-8")
    print(f"Wrote {args.out}: {len(out_data['coo_frames'])} call frames, {len(out_data['takeoff_peaks'])} flap peaks.")


if __name__ == "__main__":
    main()
