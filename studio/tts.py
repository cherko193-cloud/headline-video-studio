"""Narration: turns each script segment into speech and works out when every word is said.

Engines (config.yml -> voice.engine):
  elevenlabs  best quality, uses your ElevenLabs credits (ELEVENLABS_API_KEY secret)
  edge        free Microsoft Edge neural voice, no key needed (needs internet)
  piper       free offline voice that runs inside GitHub Actions, the backup
  auto        elevenlabs if a key is set, else edge, and piper if edge fails
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import requests

from .config import ROOT

SR = 44100
GAP = 0.28  # pause between segments, in seconds


# ---------------------------------------------------------------- text helpers
def speakable(text: str, brand: dict) -> str:
    """Rewrites text so voices read it the way a broadcaster would."""
    t = text
    if brand.get("name") and brand.get("say_as"):
        t = re.sub(re.escape(brand["name"]), brand["say_as"], t, flags=re.I)
    if brand.get("handle"):
        t = t.replace(brand["handle"], brand.get("say_as", ""))
    t = re.sub(r"\$(\d[\d,.]*)\s*(million|billion|thousand)", r"\1 \2 dollars", t, flags=re.I)
    t = re.sub(r"\$(\d[\d,.]*)\s*M\b", r"\1 million dollars", t)
    t = re.sub(r"\$(\d[\d,.]*)\s*B\b", r"\1 billion dollars", t)
    t = re.sub(r"(\d)%", r"\1 percent", t)
    t = re.sub(r"\bvs\.?\b", "versus", t, flags=re.I)
    t = re.sub(r"\bNFL\b", "N F L", t)
    t = re.sub(r"\bMLB\b", "M L B", t)
    t = re.sub(r"\bNBA\b", "N B A", t)
    t = re.sub(r"\bNHL\b", "N H L", t)
    t = t.replace("&", " and ")
    return re.sub(r"\s+", " ", t).strip()


def caption_words(text: str) -> list[str]:
    return [w for w in text.split() if re.search(r"\w", w)]


# ---------------------------------------------------------------- audio helpers
def to_wav(src: str | Path, dst: str | Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", str(SR), str(dst)],
        check=True,
    )


def read_wav(path: str | Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1 and w.getframerate() == SR
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0


def write_wav(path: str | Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def speech_bounds(audio: np.ndarray) -> tuple[float, float]:
    """Start and end of actual speech, ignoring silence at the edges."""
    win = int(SR * 0.02)
    if len(audio) < win:
        return 0.0, len(audio) / SR
    frames = audio[: len(audio) // win * win].reshape(-1, win)
    energy = np.sqrt((frames**2).mean(axis=1))
    loud = np.where(energy > max(0.01, energy.max() * 0.06))[0]
    if not len(loud):
        return 0.0, len(audio) / SR
    return loud[0] * win / SR, (loud[-1] + 1) * win / SR


def place_words(display: list[str], spoken: list[tuple[str, float, float]] | None, start: float, end: float):
    """Gives each caption word a start/end time.

    With word timings from the voice engine, display words are mapped onto them by
    their position in the text (the spoken text can differ, e.g. "$503M" vs
    "503 million dollars"). Without timings, time is shared out by word length.
    """
    n = len(display)
    if not n:
        return []
    weights = np.array([len(w) + 2 for w in display], dtype=float)
    frac_start = np.concatenate([[0], np.cumsum(weights)[:-1]]) / weights.sum()
    frac_end = np.cumsum(weights) / weights.sum()
    if spoken and len(spoken) >= 2:
        if len(spoken) == n:
            return [(display[i], spoken[i][1], max(spoken[i][2], spoken[i][1] + 0.05)) for i in range(n)]
        sw = np.array([len(s[0]) + 2 for s in spoken], dtype=float)
        s_frac = np.concatenate([[0], np.cumsum(sw)]) / sw.sum()
        s_time = np.array([spoken[0][1]] + [s[2] for s in spoken])
        to_t = lambda f: float(np.interp(f, s_frac, s_time))  # noqa: E731
        return [(display[i], to_t(frac_start[i]), to_t(frac_end[i])) for i in range(n)]
    span = end - start
    return [(display[i], start + frac_start[i] * span, start + frac_end[i] * span) for i in range(n)]


# ---------------------------------------------------------------- engines
def _elevenlabs(text: str, cfg: dict, out_wav: Path):
    key = os.environ["ELEVENLABS_API_KEY"]
    voice = cfg["voice"].get("elevenlabs_voice_id", "pNInz6obpgDQGcFmaJgB")
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        json={"text": text, "model_id": cfg["voice"].get("elevenlabs_model", "eleven_multilingual_v2")},
        timeout=120,
    )
    r.raise_for_status()
    data = r.json()
    mp3 = out_wav.with_suffix(".mp3")
    mp3.write_bytes(base64.b64decode(data["audio_base64"]))
    to_wav(mp3, out_wav)
    al = data.get("alignment") or {}
    chars, starts, ends = al.get("characters", []), al.get("character_start_times_seconds", []), al.get("character_end_times_seconds", [])
    words, cur, ws, we = [], "", None, None
    for c, s, e in zip(chars, starts, ends):
        if c.isspace():
            if cur:
                words.append((cur, ws, we))
            cur, ws = "", None
            continue
        if ws is None:
            ws = s
        cur += c
        we = e
    if cur:
        words.append((cur, ws, we))
    return words


def _edge(text: str, cfg: dict, out_wav: Path):
    import edge_tts

    async def run():
        comm = edge_tts.Communicate(
            text,
            cfg["voice"].get("edge_voice", "en-US-AndrewMultilingualNeural"),
            rate=cfg["voice"].get("edge_rate", "+0%"),
            boundary="WordBoundary",
        )
        words = []
        mp3 = out_wav.with_suffix(".mp3")
        with open(mp3, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    s = chunk["offset"] / 1e7
                    words.append((chunk["text"], s, s + chunk["duration"] / 1e7))
        return mp3, words

    mp3, words = asyncio.run(run())
    if mp3.stat().st_size < 1000:
        raise RuntimeError("Edge voice returned no audio")
    to_wav(mp3, out_wav)
    return words


_PIPER = {}


def _piper(text: str, cfg: dict, out_wav: Path):
    from piper import PiperVoice, SynthesisConfig

    model = ROOT / cfg["voice"].get("piper_model", "voices/en-us-ryan-high.onnx")
    if not model.exists():
        raise FileNotFoundError(f"Offline voice not found at {model}")
    if model not in _PIPER:
        _PIPER[model] = PiperVoice.load(str(model))
    raw = out_wav.with_suffix(".raw.wav")
    with wave.open(str(raw), "wb") as w:
        _PIPER[model].synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=cfg["voice"].get("piper_speed", 1.0)))
    to_wav(raw, out_wav)
    return None  # piper gives no word timings; they are estimated


ENGINES = {"elevenlabs": _elevenlabs, "edge": _edge, "piper": _piper}


def engine_order(cfg: dict) -> list[str]:
    choice = (cfg["voice"].get("engine") or "auto").lower()
    if choice != "auto":
        return [choice] + [e for e in ("edge", "piper") if e != choice]
    order = ["elevenlabs"] if os.environ.get("ELEVENLABS_API_KEY") else []
    return order + ["edge", "piper"]


def narrate(segments: list[dict], brand: dict, cfg: dict, workdir: Path) -> dict:
    """Speaks every segment. Returns the full narration track and timings."""
    workdir.mkdir(parents=True, exist_ok=True)
    errors = []
    for engine in engine_order(cfg):
        try:
            return _narrate_with(engine, segments, brand, cfg, workdir)
        except Exception as exc:  # noqa: BLE001
            print(f"[voice] {engine} did not work: {exc}", file=sys.stderr)
            errors.append(f"{engine}: {exc}")
    raise RuntimeError("No voice engine worked. " + " | ".join(errors))


def _narrate_with(engine: str, segments: list[dict], brand: dict, cfg: dict, workdir: Path) -> dict:
    fn = ENGINES[engine]
    lead = 0.35
    track = [np.zeros(int(SR * lead), dtype=np.float32)]
    t = lead
    seg_times, words = [], []
    for i, seg in enumerate(segments):
        wav = workdir / f"seg{i:02d}.wav"
        spoken = fn(speakable(seg["text"], brand), cfg, wav)
        audio = read_wav(wav)
        s0, s1 = speech_bounds(audio)
        audio = audio[int(max(0, s0 - 0.03) * SR) : int(min(len(audio) / SR, s1 + 0.05) * SR)]
        shift = max(0, s0 - 0.03)
        dur = len(audio) / SR
        if spoken:
            spoken = [(w, t + a - shift, t + b - shift) for w, a, b in spoken]
        for w, a, b in place_words(caption_words(seg["text"]), spoken, t, t + dur):
            words.append({"word": w, "start": round(a, 3), "end": round(b, 3), "seg": i})
        seg_times.append((t, t + dur))
        track.append(audio)
        t += dur
        if i < len(segments) - 1:
            track.append(np.zeros(int(SR * GAP), dtype=np.float32))
            t += GAP
    audio = np.concatenate(track)
    peak = float(np.abs(audio).max()) or 1.0
    audio = audio / peak * 0.89
    out = workdir / "narration.wav"
    write_wav(out, audio)
    return {"engine": engine, "wav": out, "duration": len(audio) / SR, "segments": seg_times, "words": words}


def speed_up(narr: dict, factor: float, workdir: Path) -> dict:
    """Speeds narration up (without chipmunk pitch) so the video fits the time limit."""
    out = workdir / "narration_fast.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(narr["wav"]), "-filter:a", f"atempo={factor:.4f}",
         "-ar", str(SR), "-ac", "1", str(out)],
        check=True,
    )
    narr = dict(narr)
    narr["wav"] = out
    narr["duration"] = len(read_wav(out)) / SR
    narr["segments"] = [(a / factor, b / factor) for a, b in narr["segments"]]
    narr["words"] = [{**w, "start": w["start"] / factor, "end": w["end"] / factor} for w in narr["words"]]
    return narr
