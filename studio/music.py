"""A simple background beat made from scratch, so there is nothing to license."""
from __future__ import annotations

import numpy as np

SR = 44100


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    return np.minimum(1, t / max(attack, 1e-4)) * np.exp(-t / decay)


def news_bed(seconds: float, bpm: int = 104, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    out = np.zeros(n + SR, dtype=np.float32)
    beat = 60 / bpm
    # Am - F - C - G, one chord per bar of four beats
    chords = [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [196.0, 261.63, 329.63], [196.0, 246.94, 293.66]]
    bar = beat * 4
    t_all = np.arange(int(bar * SR)) / SR
    for b in range(int(seconds / bar) + 1):
        start = int(b * bar * SR)
        freqs = chords[b % 4]
        pad = sum(np.sin(2 * np.pi * f * t_all) + 0.3 * np.sin(2 * np.pi * 2 * f * t_all) for f in freqs)
        pad *= np.minimum(1, t_all / 0.4) * np.minimum(1, (bar - t_all) / 0.4) * 0.05
        seg = out[start : start + len(pad)]
        seg += pad[: len(seg)].astype(np.float32)
        bass_f = freqs[0] / 2
        for k in range(4):
            s = start + int(k * beat * SR)
            # kick
            kn = int(0.25 * SR)
            kt = np.arange(kn) / SR
            kick = np.sin(2 * np.pi * (50 + 90 * np.exp(-kt * 30)) * kt) * _env(kn, 0.002, 0.09) * 0.55
            out[s : s + kn] += kick[: len(out[s : s + kn])]
            # bass pulse on the off-beat
            bs = s + int(beat / 2 * SR)
            bn = int(beat / 2 * SR)
            bt = np.arange(bn) / SR
            bass = np.sin(2 * np.pi * bass_f * bt) * _env(bn, 0.01, 0.12) * 0.22
            out[bs : bs + bn] += bass[: len(out[bs : bs + bn])]
            # hi-hats on eighth notes
            for h in (0, 0.5):
                hs = s + int(h * beat * SR)
                hn = int(0.04 * SR)
                hat = np.diff(rng.standard_normal(hn + 1)) * _env(hn, 0.001, 0.012) * 0.06
                out[hs : hs + hn] += hat[: len(out[hs : hs + hn])].astype(np.float32)
            # snare-ish clap on beats 2 and 4
            if k in (1, 3):
                cn = int(0.15 * SR)
                clap = rng.standard_normal(cn) * _env(cn, 0.001, 0.05) * 0.12
                out[s : s + cn] += clap[: len(out[s : s + cn])].astype(np.float32)
    out = out[:n]
    fade = int(1.5 * SR)
    out[-fade:] *= np.linspace(1, 0, fade)
    out[: int(0.3 * SR)] *= np.linspace(0, 1, int(0.3 * SR))
    return out / (np.abs(out).max() or 1)
