"""Turns a headline (plus optional facts, link or your own script) into a video script.

A script is a list of segments. Each segment is one or two sentences of narration
plus the graphic shown while it is read:

    {"kind": "hook" | "fact" | "question" | "cta",
     "text": "what the narrator says and the captions show",
     "card": {"title": "BY THE NUMBERS", "value": "$503M", "body": "..."}}

Three ways to write it, tried in this order:
  1. Your own script (pasted in the form). Used word for word.
  2. Gemini, if a GEMINI_API_KEY secret is set. Writes a ~60 second script
     from the headline, your facts and the article link.
  3. A built-in template that uses only the headline and the facts you typed.
     It never makes up facts, so it is shorter when you give fewer facts.
"""
from __future__ import annotations

import json
import os
import re
import sys

import requests

CARD_TITLES = ["KEY DETAIL", "THE STORY", "WHAT IT MEANS", "WORTH NOTING", "WHAT'S NEXT", "THE BIG PICTURE"]

NUMBER_RE = re.compile(
    r"(?P<ctx>Super Bowl|Week|Game|No\.)?\s*(?P<pre>\$)?(?P<num>\d[\d,]*(?:\.\d+)?)(?:\s*-\s*|\s*)(?P<unit>%|percent|million|billion|M\b|B\b|K\b|"
    r"years?|yards?|touchdowns?|TDs?|games?|wins?|losses|points?|seasons?|home runs?|HRs?|strikeouts?|"
    r"picks?|draft|sacks?|interceptions?|catches|receptions|innings|runs|RBIs?|days?|weeks?|months?)?",
    re.IGNORECASE,
)

UNIT_SHORT = {"million": "M", "billion": "B", "percent": "%"}

# A headline that starts with "What if" makes a what-if video: a "WHAT-IF · NOT FACT"
# label stays on screen the whole time and guesses are titled PROJECTION.
WHAT_IF_RE = re.compile(r"^\W*what[\s-]*if\b", re.IGNORECASE)
PROJECTION_RE = re.compile(r"\b(would|projection|projected)\b", re.IGNORECASE)


def label_what_if(script: dict) -> dict:
    if not WHAT_IF_RE.match(script.get("headline", "")):
        return script
    script["label"] = "WHAT-IF · NOT FACT"
    script["pill"] = "WHAT-IF"
    for seg in script["segments"]:
        if seg["kind"] == "hook":
            seg["card"]["title"] = "WHAT-IF"
        elif seg["kind"] == "fact" and PROJECTION_RE.search(seg["text"]):
            seg["card"]["title"] = "PROJECTION"
    return script


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'$])", text)
    return [p.strip() for p in parts if p.strip()]


def find_stat(sentence: str) -> str | None:
    """Pulls the most eye-catching number out of a sentence, e.g. '$503M' or '10 YEARS'."""
    best = None
    for m in NUMBER_RE.finditer(sentence):
        num = m.group("num").rstrip(",")
        if not m.group("pre") and not m.group("unit") and len(num.replace(",", "")) < 2:
            continue  # skip lone small numbers like "a 3-game stretch"
        unit = (m.group("unit") or "").strip()
        if m.group("ctx"):
            best = (9, f"{m.group('ctx')} {num}".upper())
            continue
        unit_l = unit.lower()
        if unit_l.endswith("s") is False and unit_l in ("year", "yard", "game", "season", "week", "day", "month"):
            is_year = num.isdigit() and 1800 <= int(num) <= 2100
            unit = unit_l if num == "1" or is_year else unit_l + "s"
        if unit_l in UNIT_SHORT:
            unit = UNIT_SHORT[unit_l]
            value = f"{m.group('pre') or ''}{num}{unit}"
        elif unit == "%":
            value = f"{num}%"
        elif unit:
            value = f"{m.group('pre') or ''}{num} {unit.upper()}"
        else:
            value = f"{m.group('pre') or ''}{num}"
        score = (2 if m.group("pre") else 0) + (1 if unit else 0) + len(num) / 10
        if best is None or score > best[0]:
            best = (score, value)
    return best[1] if best else None


def short_phrase(sentence: str, max_words: int = 9) -> str:
    words = sentence.rstrip(".!?").split()
    return " ".join(words[:max_words]) + ("..." if len(words) > max_words else "")


SCORE_RE = re.compile(r"\b(\d{1,3})\s?[-–]\s?(\d{1,3})\b")


def make_card(sentence: str, index: int) -> dict:
    score = SCORE_RE.search(sentence)
    if score and not re.search(r"\d{1,3}\s?[-–]\s?\d{1,3}\s*(?:record|season)", sentence, re.I):
        return {"title": "THE SCORE", "value": f"{score.group(1)}-{score.group(2)}", "body": short_phrase(sentence, 20)}
    stat = find_stat(sentence)
    if stat:
        return {"title": "BY THE NUMBERS", "value": stat, "body": short_phrase(sentence, 20)}
    return {"title": CARD_TITLES[index % len(CARD_TITLES)], "value": "", "body": short_phrase(sentence, 24)}


def _cta(brand: dict) -> dict:
    return {"kind": "cta", "text": brand.get("cta_spoken") or f"Follow {brand['name']} for more.", "card": {}}


def from_own_script(headline: str, own: str, brand: dict) -> dict:
    sentences = split_sentences(own)
    segments: list[dict] = []
    cta_given = bool(sentences) and re.search(r"\bfollow\b", sentences[-1], re.I)
    body = sentences[:-1] if cta_given else sentences
    for i, s in enumerate(body):
        if segments and segments[-1]["kind"] == "question":
            segments[-1]["text"] += " " + s  # e.g. "Drop your take in the comments."
            continue
        if i == 0:
            segments.append({"kind": "hook", "text": s, "card": {"title": "BREAKING", "body": headline}})
        elif s.endswith("?") and i >= len(body) - 2:
            segments.append({"kind": "question", "text": s, "card": {"title": "YOUR TAKE", "body": s}})
        else:
            segments.append({"kind": "fact", "text": s, "card": make_card(s, i)})
    segments.append({"kind": "cta", "text": sentences[-1], "card": {}} if cta_given else _cta(brand))
    return label_what_if({"headline": headline, "segments": merge_short(segments), "source": "your script"})


def from_template(headline: str, facts: list[str], brand: dict) -> dict:
    hook = headline.strip().rstrip(".!") + "."
    segments = [{"kind": "hook", "text": f"Breaking news. {hook}", "card": {"title": "BREAKING", "body": headline}}]
    for i, fact in enumerate(facts):
        fact = fact.strip().lstrip("-•* ").strip()
        if not fact:
            continue
        if fact[-1] not in ".!?":
            fact += "."
        segments.append({"kind": "fact", "text": fact, "card": make_card(fact, i)})
    q = "What do you think? Let us know in the comments."
    segments.append({"kind": "question", "text": q, "card": {"title": "YOUR TAKE", "body": "What do you think?"}})
    segments.append(_cta(brand))
    return {"headline": headline, "segments": segments, "source": "template"}


def merge_short(segments: list[dict]) -> list[dict]:
    """Joins very short fact sentences onto the one before so cards don't flash by."""
    out: list[dict] = []
    for seg in segments:
        if out and seg["kind"] == "fact" and out[-1]["kind"] == "fact" and len(seg["text"].split()) < 6:
            out[-1]["text"] += " " + seg["text"]
            if not out[-1]["card"].get("value"):
                out[-1]["card"] = make_card(out[-1]["text"], len(out))
            continue
        out.append(seg)
    return out


def fetch_article_text(url: str, limit: int = 7000) -> str:
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (headline-video-studio)"})
        r.raise_for_status()
        html = r.text
    except Exception as exc:  # noqa: BLE001
        print(f"[script] could not read the article link: {exc}", file=sys.stderr)
        return ""
    html = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>", " ", html)
    paras = re.findall(r"(?is)<p[^>]*>(.*?)</p>", html)
    text = " ".join(re.sub(r"<[^>]+>", " ", p) for p in paras) or re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


GEMINI_PROMPT = """You write narration for 60-second vertical sports news videos for the page {brand_name}.

Write a script about this headline:
HEADLINE: {headline}

FACTS FROM THE CREATOR (trust these):
{facts}

ARTICLE TEXT (may be empty):
{article}

Rules:
- About {target_words} words in total, spoken naturally, punchy, like a TikTok sports news recap.
- Use ONLY facts found in the headline, the creator's facts or the article text. Never invent stats, quotes, dates or names. If there is little information, write a shorter script rather than guessing.
- Never use these words: {avoid}. No gambling talk of any kind.
- Segment 1 is a hook (one or two short sentences). Then 3 to 6 fact segments, one or two sentences each. Then one question to the viewer to spark comments. Do not write a sign-off; the app adds it.
- For each fact segment give a short on-screen card: title (2-3 words, uppercase) and value (a short stat like "$503M" or "10 YEARS", or "" if there is no number), and body (under 12 words).

Reply with JSON only, in this shape:
{{"segments": [{{"kind": "hook|fact|question", "text": "...", "card": {{"title": "...", "value": "...", "body": "..."}}}}],
  "caption": "a one-line social caption", "hashtags": ["#tag", "..."]}}
"""


def from_gemini(headline: str, facts: list[str], link: str, brand: dict, cfg: dict) -> dict | None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    article = fetch_article_text(link) if link else ""
    prompt = GEMINI_PROMPT.format(
        brand_name=brand["name"],
        headline=headline,
        facts="\n".join(f"- {f}" for f in facts) or "(none)",
        article=article or "(none)",
        target_words=cfg.get("writer", {}).get("target_words", 150),
        avoid=", ".join(cfg.get("avoid_words", [])),
    )
    models = [cfg.get("writer", {}).get("gemini_model", "gemini-2.5-flash"), "gemini-flash-latest"]
    for model in dict.fromkeys(models):
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
                },
                timeout=90,
            )
            if r.status_code == 404:
                continue
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text)
            segs = []
            for s in data.get("segments", []):
                kind = s.get("kind") if s.get("kind") in ("hook", "fact", "question") else "fact"
                card = s.get("card") or {}
                if kind == "hook":
                    card = {"title": "BREAKING", "body": headline}
                segs.append({"kind": kind, "text": str(s.get("text", "")).strip(), "card": card})
            segs = [s for s in segs if s["text"]]
            if not segs:
                raise ValueError("empty script")
            segs.append(_cta(brand))
            return {
                "headline": headline,
                "segments": segs,
                "caption": data.get("caption", ""),
                "hashtags": data.get("hashtags", []),
                "source": f"Gemini ({model})",
            }
        except Exception as exc:  # noqa: BLE001
            print(f"[script] Gemini did not work ({exc}); using the built-in template.", file=sys.stderr)
            return None
    return None


def flagged_words(script: dict, avoid: list[str]) -> list[str]:
    text = " ".join(s["text"] for s in script["segments"]).lower()
    return sorted({w for w in avoid if re.search(rf"(?<![\w]){re.escape(w.lower())}(?![\w])", text)})


def build_script(headline: str, facts: list[str], own_script: str, link: str, brand: dict, cfg: dict) -> dict:
    if own_script.strip():
        script = from_own_script(headline, own_script, brand)
    else:
        script = from_gemini(headline, facts, link, brand, cfg) or from_template(headline, facts, brand)
    script.setdefault("caption", headline)
    tags = script.get("hashtags") or []
    script["hashtags"] = list(dict.fromkeys([*tags, *brand.get("hashtags", [])]))[:8]
    script["flagged_words"] = flagged_words(script, cfg.get("avoid_words", []))
    return script
