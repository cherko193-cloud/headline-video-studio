"""Makes one video. Run it from GitHub Actions or on any computer with Python and ffmpeg.

Examples:
    python -m studio.make --headline "Bills clinch the AFC East" --facts "Buffalo beat Miami 31-17." --out out
    python -m studio.make --event "$GITHUB_EVENT_PATH" --out out      # inside GitHub Actions
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

from .config import get_brand, load_config
from .music import news_bed
from .render import Renderer, write_srt
from .script import build_script
from .tts import SR, narrate, read_wav, speed_up, write_wav

FIELD_NAMES = {
    "headline": "headline",
    "key facts": "facts",
    "facts": "facts",
    "your own script": "script",
    "script": "script",
    "article link": "link",
    "link": "link",
    "page": "brand",
    "brand": "brand",
}


def parse_issue(event: dict) -> dict:
    """Reads the answers from the 'Make a video' issue form."""
    issue = event.get("issue") or {}
    body = issue.get("body") or ""
    fields: dict[str, str] = {}
    for block in re.split(r"^###\s+", body, flags=re.M)[1:]:
        label, _, value = block.partition("\n")
        value = value.strip()
        if value in ("_No response_", "None"):
            value = ""
        label = re.sub(r"\(.*?\)", "", label).strip().lower()
        for name, key in FIELD_NAMES.items():
            if label.startswith(name):
                fields.setdefault(key, value)
                break
    title = issue.get("title") or ""
    m = re.search(r"\[(\w[\w.]*)\]", title)
    if m:  # the phone page puts the chosen page in the title, e.g. "🎬 [sportspicks1024] ..."
        fields["brand"] = m.group(1)
    if not fields.get("headline"):
        fields["headline"] = re.sub(r"^\W*(video|🎬)\W*|\[.*?\]", "", title, flags=re.I).strip()
    fields["issue_number"] = issue.get("number")
    return fields


def parse_dispatch(event: dict) -> dict:
    inputs = event.get("inputs") or {}
    return {k: inputs.get(k, "") for k in ("headline", "facts", "script", "link", "brand")}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "video"


def mix_audio(narr: dict, duration: float, cfg: dict, out: Path) -> None:
    voice = read_wav(narr["wav"])
    n = int(duration * SR)
    track = np.zeros(n, dtype=np.float32)
    track[: min(n, len(voice))] = voice[:n]
    if cfg["video"].get("music", True):
        bed = news_bed(duration)[:n]
        # lower the music while the narrator talks
        env = np.abs(track)
        k = int(0.15 * SR)
        env = np.convolve(env, np.ones(k) / k, mode="same")
        duck = 1 - 0.55 * np.clip(env / 0.05, 0, 1)
        track[: len(bed)] += bed * cfg["video"].get("music_volume", 0.1) * duck[: len(bed)]
    write_wav(out, track / max(1.0, float(np.abs(track).max()) / 0.95))


def make_video(headline: str, facts_text: str, own_script: str, link: str, brand_key: str, out_root: Path,
               cfg: dict | None = None) -> dict:
    t0 = time.time()
    cfg = cfg or load_config()
    brand = get_brand(cfg, brand_key)
    headline = re.sub(r"\s+", " ", headline).strip()
    if not headline:
        raise ValueError("A headline is needed.")
    facts = [f for f in (facts_text or "").splitlines() if f.strip()]
    script = build_script(headline, facts, own_script or "", link or "", brand, cfg)
    print(f"[make] script from {script['source']}: {len(script['segments'])} parts", flush=True)

    out = out_root / slugify(headline)
    work = out / "work"
    out.mkdir(parents=True, exist_ok=True)
    narr = narrate(script["segments"], brand, cfg, work)
    print(f"[make] narration by {narr['engine']}: {narr['duration']:.1f}s", flush=True)

    limit = cfg["video"].get("max_seconds", 60) - cfg["video"].get("end_card_seconds", 1.2)
    if narr["duration"] > limit:
        factor = narr["duration"] / limit
        if factor > 1.3:
            print(f"[make] the script is long ({narr['duration']:.0f}s); speeding up as much as sounds natural "
                  "and trimming the end", file=sys.stderr)
            factor = 1.3
        narr = speed_up(narr, factor, work)

    renderer = Renderer(script, narr, brand, cfg)
    audio = work / "mix.wav"
    mix_audio(narr, renderer.duration, cfg, audio)
    mp4 = out / "video.mp4"
    renderer.render(audio, mp4)
    thumb_t = min(renderer.seg_times[0][1] - 0.2, 2.8)
    renderer.frame(max(1.2, thumb_t)).save(out / "thumbnail.jpg", quality=88)
    write_srt(narr["words"], out / "captions.srt")

    caption = script.get("caption") or headline
    post = f"{caption}\n\n{' '.join(script['hashtags'])}\n"
    (out / "post.txt").write_text(post, encoding="utf-8")
    info = {
        "headline": headline,
        "brand": brand["key"],
        "script_source": script["source"],
        "voice": narr["engine"],
        "seconds": round(renderer.duration, 1),
        "flagged_words": script["flagged_words"],
        "narration": [s["text"] for s in script["segments"]],
        "render_seconds": round(time.time() - t0, 1),
        "folder": str(out),
        "slug": out.name,
    }
    (out / "script.json").write_text(json.dumps({**script, **info}, indent=2), encoding="utf-8")
    print(f"[make] done: {mp4} ({info['seconds']}s video, took {info['render_seconds']}s)", flush=True)
    return info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Turn a sports headline into a 60-second vertical video.")
    p.add_argument("--headline", default="")
    p.add_argument("--facts", default="", help="key facts, one per line")
    p.add_argument("--script", default="", help="your own narration (used word for word)")
    p.add_argument("--script-file", default="")
    p.add_argument("--link", default="", help="article link (used by the Gemini writer)")
    p.add_argument("--brand", default="")
    p.add_argument("--event", default="", help="GitHub event JSON (issue or workflow_dispatch)")
    p.add_argument("--out", default="out")
    p.add_argument("--config", default="")
    a = p.parse_args(argv)

    fields = {"headline": a.headline, "facts": a.facts, "script": a.script, "link": a.link, "brand": a.brand}
    if a.script_file:
        fields["script"] = Path(a.script_file).read_text(encoding="utf-8")
    if a.event:
        event = json.loads(Path(a.event).read_text(encoding="utf-8"))
        parsed = parse_issue(event) if "issue" in event else parse_dispatch(event)
        fields.update({k: v for k, v in parsed.items() if v})

    cfg = load_config(a.config or None)
    info = make_video(fields["headline"], fields.get("facts", ""), fields.get("script", ""), fields.get("link", ""),
                      fields.get("brand", ""), Path(a.out), cfg)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"slug={info['slug']}\nfolder={info['folder']}\nseconds={info['seconds']}\n")
            f.write(f"voice={info['voice']}\nsource={info['script_source']}\n")
            f.write(f"flagged={', '.join(info['flagged_words'])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
