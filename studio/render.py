"""Draws the animated 1080x1920 graphics frame by frame and encodes the MP4 with ffmpeg."""
from __future__ import annotations

import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import ROOT, hex_rgb

FONTS = {
    "black": ROOT / "assets/fonts/InterDisplay-Black.otf",
    "blackit": ROOT / "assets/fonts/InterDisplay-BlackItalic.otf",
    "bold": ROOT / "assets/fonts/Inter-Bold.otf",
    "xbold": ROOT / "assets/fonts/Inter-ExtraBold.otf",
}
SYSTEM_FONTS = Path("/usr/share/fonts/opentype/inter")


# ---------------------------------------------------------------- small helpers
@lru_cache(maxsize=256)
def font(key: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONTS[key]
    if not path.exists():  # fall back to the system copy from the fonts-inter package
        path = SYSTEM_FONTS / path.name
    return ImageFont.truetype(str(path), size)


@lru_cache(maxsize=4096)
def text_img(text: str, key: str, size: int, fill: tuple, stroke: int = 0, stroke_fill: tuple = (0, 0, 0)) -> Image.Image:
    f = font(key, size)
    l, t, r, b = f.getbbox(text, stroke_width=stroke)
    im = Image.new("RGBA", (max(1, r - l + 8), max(1, b - t + 8)), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((4 - l, 4 - t), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
    return im


def wrap(text: str, key: str, size: int, max_w: int) -> list[str]:
    f = font(key, size)
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if f.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def fit(text: str, key: str, max_w: int, max_lines: int, start: int, smallest: int) -> tuple[int, list[str]]:
    size = start
    while size > smallest:
        lines = wrap(text, key, size, max_w)
        if len(lines) <= max_lines and all(font(key, size).getlength(l) <= max_w for l in lines):
            return size, lines
        size -= 4
    return smallest, wrap(text, key, smallest, max_w)[:max_lines]


def ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def ease_back(x: float) -> float:
    x = min(1.0, max(0.0, x))
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def with_alpha(im: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return im
    out = im.copy()
    out.putalpha(im.getchannel("A").point(lambda v: int(v * max(0.0, a))))
    return out


def paste(canvas: Image.Image, im: Image.Image, x: float, y: float, alpha: float = 1.0) -> None:
    if alpha <= 0.01:
        return
    im = with_alpha(im, alpha)
    canvas.paste(im, (int(x), int(y)), im)


def scaled(im: Image.Image, s: float) -> Image.Image:
    if abs(s - 1) < 0.01:
        return im
    return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.BILINEAR)


def mix(c1: tuple, c2: tuple, k: float) -> tuple:
    return tuple(int(a + (b - a) * k) for a, b in zip(c1, c2))


NUM_RE = re.compile(r"^(\D*?)(\d[\d,]*(?:\.\d+)?)(.*)$")


def count_up(value: str, k: float) -> str:
    m = NUM_RE.match(value)
    if not m or k >= 1 or re.search(r"\d\s?-\s?\d", value):
        return value
    pre, num, post = m.groups()
    target = float(num.replace(",", ""))
    decimals = len(num.split(".")[1]) if "." in num else 0
    cur = target * ease_out(k)
    s = f"{cur:,.{decimals}f}" if "," in num else f"{cur:.{decimals}f}"
    return f"{pre}{s}{post}"


# ---------------------------------------------------------------- captions
def caption_chunks(words: list[dict]) -> list[dict]:
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= 3 or sum(len(x["word"]) for x in cur) + len(w["word"]) > 18 or w["seg"] != cur[-1]["seg"]
                    or re.search(r"[.,!?;:]$", cur[-1]["word"])):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    out = []
    for i, c in enumerate(chunks):
        end = chunks[i + 1][0]["start"] if i + 1 < len(chunks) and chunks[i + 1][0]["seg"] == c[0]["seg"] else c[-1]["end"] + 0.25
        out.append({"words": c, "start": c[0]["start"], "end": end, "seg": c[0]["seg"]})
    return out


def clean_caption(word: str) -> str:
    return re.sub(r"[.,;:\"“”]+$", "", re.sub(r"^[\"“”]+", "", word)).upper()


def write_srt(words: list[dict], path: Path) -> None:
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    lines = []
    for i, c in enumerate(caption_chunks(words), 1):
        text = " ".join(w["word"] for w in c["words"])
        lines += [str(i), f"{ts(c['start'])} --> {ts(c['end'])}", text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- the renderer
class Renderer:
    def __init__(self, script: dict, narr: dict, brand: dict, cfg: dict):
        v = cfg["video"]
        self.W, self.H, self.fps = v.get("width", 1080), v.get("height", 1920), v.get("fps", 30)
        self.script, self.narr, self.brand = script, narr, brand
        self.segs = script["segments"]
        self.seg_times = narr["segments"]
        limit = v.get("max_seconds", 60)
        self.duration = min(limit, narr["duration"] + v.get("end_card_seconds", 1.2))
        if limit - self.duration <= v.get("pad_to_max_within", 0):
            self.duration = float(limit)  # hold the follow card so the video is exactly the max length
        self.accent = hex_rgb(brand.get("accent", "#D4AF37"))
        self.alert = hex_rgb(brand.get("alert", "#D7263D"))
        self.white = hex_rgb(brand.get("text", "#FFFFFF"))
        self.top = hex_rgb(brand.get("bg_top", "#0B1A33"))
        self.bottom = hex_rgb(brand.get("bg_bottom", "#000000"))
        self.dark = (8, 12, 20)
        self.cta_index = next((i for i, s in enumerate(self.segs) if s["kind"] == "cta"), len(self.segs) - 1)
        self.cta_start = self.seg_times[self.cta_index][0] - 0.15
        self.chunks = caption_chunks(narr["words"])
        self._build_background()
        self._build_particles()
        self._build_cards()
        self._build_header()

    # ---- static layers
    def _build_background(self) -> None:
        W, H = self.W, self.H
        self.period = 220
        y = np.linspace(0, 1, H)[:, None]
        grad = np.array(self.top)[None, None, :] * (1 - y[..., None]) + np.array(self.bottom)[None, None, :] * y[..., None]
        grad = np.repeat(grad, W + self.period, axis=1)
        # soft glow near the top
        yy, xx = np.mgrid[0:H, 0 : W + self.period]
        glow = np.exp(-(((xx - W * 0.5) / (W * 0.9)) ** 2 + ((yy - H * 0.32) / (H * 0.35)) ** 2))
        grad = grad + glow[..., None] * np.array(self.accent)[None, None, :] * 0.10
        # diagonal stripes that slide sideways
        stripes = ((xx + yy * 0.6) % self.period) < 70
        grad = grad + stripes[..., None] * 7.0
        # vignette
        vig = 1 - 0.55 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 2.2
        grad = grad * np.clip(vig, 0.45, 1)[..., None]
        self.bg = Image.fromarray(np.clip(grad, 0, 255).astype(np.uint8), "RGB")

    def _build_particles(self) -> None:
        rng = np.random.default_rng(1024)
        n = 55
        self.particles = list(zip(rng.uniform(0, self.W, n), rng.uniform(0, self.H, n), rng.uniform(25, 90, n),
                                  rng.uniform(2, 6, n), rng.uniform(0, 6.28, n)))

    def _build_header(self) -> None:
        self.brand_img = text_img(self.brand["name"], "blackit", 50, self.white)
        self.handle_img = text_img(self.brand.get("handle", ""), "bold", 34, (*self.white, 200))
        self.breaking_img = text_img(self.script.get("pill") or "BREAKING NEWS", "black", 40, self.white)
        self.label_img = text_img(self.script["label"], "black", 34, self.dark) if self.script.get("label") else None

    def _panel(self, w: int, h: int, fill_alpha: int = 225) -> Image.Image:
        im = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((20, 26, 20 + w, 26 + h), radius=28, fill=(0, 0, 0, 120))
        im = im.filter(ImageFilter.GaussianBlur(10))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((20, 20, 20 + w, 20 + h), radius=28, fill=(*mix(self.top, (0, 0, 0), 0.35), fill_alpha),
                            outline=(*self.accent, 255), width=4)
        d.rectangle((20, 48, 34, 20 + h - 28), fill=(*self.accent, 255))
        return im

    def _build_cards(self) -> None:
        """Pre-draws every segment's card so each frame only has to move it."""
        self.cards = []
        cw = self.W - 120
        for seg in self.segs:
            card = seg.get("card") or {}
            kind = seg["kind"]
            if kind == "hook":
                size, lines = fit(seg["card"].get("body", self.script["headline"]).upper(), "blackit", cw - 20, 5, 124, 64)
                self.cards.append({"kind": "hook", "size": size, "lines": lines})
                continue
            if kind == "cta":
                self.cards.append({"kind": "cta"})
                continue
            title = (card.get("title") or ("YOUR TAKE" if kind == "question" else "KEY DETAIL")).upper()[:28]
            value = str(card.get("value") or "").upper()
            body = str(card.get("body") or seg["text"])
            inner = cw - 110
            title_img = text_img(title, "black", 46, self.dark)
            vsize, vlines = fit(value, "black", inner, 1, 210, 90) if value else (0, [])
            bsize, blines = fit(body.upper() if kind == "question" else body, "xbold", inner, 4 if not value else 3, 64, 42)
            h = 110 + (vsize + 40 if value else 30) + len(blines) * int(bsize * 1.22) + 50
            if kind == "question":
                h += 150
            panel = self._panel(cw, h)
            d = ImageDraw.Draw(panel)
            tw = title_img.width + 50
            d.rounded_rectangle((60, 50, 60 + tw, 50 + 74), radius=14, fill=(*self.accent, 255))
            panel.paste(title_img, (85, 50 + (74 - title_img.height) // 2), title_img)
            y = 160
            if kind == "question":
                q = text_img("?", "black", 150, self.dark)
                d.ellipse((60, y, 60 + 170, y + 170), fill=(*self.accent, 255))
                panel.paste(q, (60 + (170 - q.width) // 2, y + (170 - q.height) // 2 - 4), q)
                y += 200
            value_y = y
            if value:
                y += vsize + 40
            for line in blines:
                li = text_img(line, "xbold", bsize, self.white)
                panel.paste(li, (60, y), li)
                y += int(bsize * 1.22)
            self.cards.append({"kind": kind, "panel": panel, "value": vlines[0] if vlines else "", "vsize": vsize,
                               "value_y": value_y})

    # ---- per-frame pieces
    def seg_at(self, t: float) -> int:
        idx = 0
        for i, (a, _) in enumerate(self.seg_times):
            if t >= a - 0.12:
                idx = i
        return idx

    def draw_particles(self, canvas: Image.Image, d: ImageDraw.ImageDraw, t: float) -> None:
        for x0, y0, speed, size, ph in self.particles:
            y = (y0 - t * speed) % self.H
            x = x0 + math.sin(t * 0.8 + ph) * 18
            k = 0.35 + 0.35 * (0.5 + 0.5 * math.sin(t * 2 + ph))
            c = mix(self.bottom if y > self.H / 2 else self.top, self.accent, k)
            d.ellipse((x - size, y - size, x + size, y + size), fill=c)

    def draw_header(self, canvas: Image.Image, d: ImageDraw.ImageDraw, t: float) -> None:
        k = ease_out(t / 0.6)
        x = 60 - (1 - k) * 400
        paste(canvas, self.brand_img, x, 180)
        d.rectangle((x, 180 + self.brand_img.height + 6, x + 120 * k, 180 + self.brand_img.height + 12), fill=self.accent)
        if not self.label_img:  # a what-if label takes the handle's spot
            paste(canvas, self.handle_img, self.W - 60 - self.handle_img.width, 196, 0.85 * k)
        # progress bar
        p = min(1, t / self.duration)
        d.rectangle((60, 286, self.W - 60, 292), fill=mix(self.top, self.white, 0.18))
        d.rectangle((60, 286, 60 + (self.W - 120) * p, 292), fill=self.accent)

    def draw_label(self, canvas: Image.Image) -> None:
        """Keeps the what-if label in the top corner for the whole video, end card included."""
        if not self.label_img:
            return
        d = ImageDraw.Draw(canvas)
        w, h = self.label_img.width + 48, 60
        x, y = self.W - 60 - w, 180
        d.rounded_rectangle((x, y, x + w, y + h), radius=30, fill=self.accent)
        paste(canvas, self.label_img, x + 24, y + (h - self.label_img.height) // 2)

    def draw_hook(self, canvas: Image.Image, d: ImageDraw.ImageDraw, t: float, card: dict, a: float, b: float) -> None:
        local = t - a
        # breaking pill
        if local > 0:
            pk = ease_back(local / 0.35)
            pw = self.breaking_img.width + 80
            px, py = 60, 350
            d.rounded_rectangle((px, py, px + pw * pk, py + 70), radius=35, fill=self.alert)
            if pk > 0.9:
                blink = 0.5 + 0.5 * math.sin(t * 9)
                d.ellipse((px + 22, py + 26, px + 40, py + 44), fill=mix(self.alert, self.white, blink))
                paste(canvas, self.breaking_img, px + 54, py + (70 - self.breaking_img.height) // 2)
        size, lines = card["size"], card["lines"]
        y = 470
        n = 0
        for line in lines:
            x = 70
            for word in line.split():
                start = 0.15 + n * 0.07
                k = (local - start) / 0.22
                if k > 0:
                    im = text_img(word, "blackit", size, self.white, 4, (0, 0, 0))
                    s = 1 + 0.35 * (1 - ease_out(k))
                    si = scaled(im, s)
                    paste(canvas, si, x - (si.width - im.width) / 2, y - (si.height - im.height) / 2, min(1, k * 1.5))
                x += font("blackit", size).getlength(word + " ")
                n += 1
            y += int(size * 1.08)
        grow = ease_out((local - 0.15 - n * 0.07) / 0.5)
        if grow > 0:
            d.rectangle((70, y + 20, 70 + 520 * grow, y + 34), fill=self.accent)

    def draw_card(self, canvas: Image.Image, t: float, card: dict, a: float, b: float) -> None:
        local = t - a
        k_in = ease_back(local / 0.45)
        k_out = ease_out((t - (b + 0.05)) / 0.25) if t > b + 0.05 else 0
        x = 40 + (1 - k_in) * self.W * 0.9 - k_out * self.W
        y = 360 + math.sin(local * 1.6) * 6
        panel = card["panel"]
        paste(canvas, panel, x, y, min(1, local / 0.2) * (1 - k_out))
        if card["value"]:
            val = count_up(card["value"], (local - 0.25) / 0.8)
            vi = text_img(val, "black", card["vsize"], self.accent)
            paste(canvas, vi, x + 60, y + card["value_y"], min(1, local / 0.2) * (1 - k_out))

    def draw_wipe(self, d: ImageDraw.ImageDraw, t: float) -> None:
        for i, (a, _) in enumerate(self.seg_times):
            if i == 0 or i == self.cta_index:
                continue
            k = (t - (a - 0.12)) / 0.3
            if 0 <= k <= 1:
                x = -300 + k * (self.W + 600)
                d.polygon([(x, 330), (x + 140, 330), (x + 40, 1250), (x - 100, 1250)], fill=self.accent)

    def draw_captions(self, canvas: Image.Image, t: float) -> None:
        chunk = None
        for c in self.chunks:
            if c["start"] - 0.05 <= t < c["end"] and c["seg"] != self.cta_index:
                chunk = c
        if not chunk:
            return
        size, stroke = 86, 10
        words = [clean_caption(w["word"]) for w in chunk["words"]]
        f = font("black", size)
        space = f.getlength(" ") + stroke * 1.6
        lines, cur, cur_w = [], [], 0.0
        for i, w in enumerate(words):
            ww = f.getlength(w)
            if cur and cur_w + space + ww > 900:
                lines.append(cur)
                cur, cur_w = [], 0.0
            cur.append(i)
            cur_w += (space if len(cur) > 1 else 0) + ww
        lines.append(cur)
        appear = ease_out((t - chunk["start"] + 0.05) / 0.12)
        y = 1250 + (1 - appear) * 30 - (len(lines) - 1) * size * 0.55
        for line in lines:
            total = sum(f.getlength(words[i]) for i in line) + space * (len(line) - 1)
            x = (self.W - total) / 2
            for i in line:
                w = chunk["words"][i]
                active = w["start"] - 0.03 <= t < max(w["end"], w["start"] + 0.12)
                color = self.accent if active else self.white
                im = text_img(words[i], "black", size, color, stroke, (0, 0, 0))
                if active:
                    si = scaled(im, 1.08)
                    paste(canvas, si, x - 4 - (si.width - im.width) / 2, y - 4 - (si.height - im.height) / 2, appear)
                else:
                    paste(canvas, im, x - 4, y - 4, appear)
                x += f.getlength(words[i]) + space
            y += size * 1.12

    def draw_end(self, canvas: Image.Image, d: ImageDraw.ImageDraw, t: float) -> None:
        local = t - self.cta_start
        if local < 0:
            return
        k = ease_out(local / 0.4)
        shade = Image.new("RGB", (self.W, self.H), mix(self.bottom, (0, 0, 0), 0.4))
        canvas.paste(shade, (0, 0), Image.new("L", (self.W, self.H), int(215 * k)))
        d = ImageDraw.Draw(canvas)
        name = text_img(self.brand["name"], "blackit", 96, self.white)
        if name.width > self.W - 120:
            name = scaled(name, (self.W - 120) / name.width)
        s = 0.8 + 0.2 * ease_back(local / 0.5)
        ni = scaled(name, s)
        paste(canvas, ni, (self.W - ni.width) / 2, 640 - ni.height / 2, k)
        lw = 360 * ease_out((local - 0.2) / 0.4)
        d.rectangle((self.W / 2 - lw / 2, 720, self.W / 2 + lw / 2, 732), fill=self.accent)
        pulse = 1 + 0.04 * math.sin(local * 6)
        btn_txt = text_img("FOLLOW " + self.brand.get("handle", ""), "black", 54, self.dark)
        bw, bh = btn_txt.width + 110, 120
        btn = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        ImageDraw.Draw(btn).rounded_rectangle((0, 0, bw - 1, bh - 1), radius=60, fill=(*self.accent, 255))
        btn.paste(btn_txt, ((bw - btn_txt.width) // 2, (bh - btn_txt.height) // 2), btn_txt)
        bk = ease_back((local - 0.3) / 0.4)
        if bk > 0:
            bi = scaled(btn, max(0.05, bk * pulse))
            paste(canvas, bi, (self.W - bi.width) / 2, 860 - bi.height / 2 + bh / 2)
        cta = self.brand.get("cta", "")
        if cta:
            size, lines = fit(cta, "xbold", self.W - 160, 2, 50, 34)
            y = 1040
            for line in lines:
                li = text_img(line, "xbold", size, self.white)
                paste(canvas, li, (self.W - li.width) / 2, y, ease_out((local - 0.5) / 0.4))
                y += int(size * 1.25)

    def frame(self, t: float) -> Image.Image:
        off = int((t * 40) % self.period)
        canvas = self.bg.crop((off, 0, off + self.W, self.H))
        d = ImageDraw.Draw(canvas)
        self.draw_particles(canvas, d, t)
        self.draw_header(canvas, d, t)
        i = self.seg_at(t)
        for j in (i - 1, i):  # previous card slides out while the new one comes in
            if j < 0 or j >= self.cta_index:
                continue
            a, b = self.seg_times[j]
            end = self.seg_times[j + 1][0] - 0.12 if j + 1 < len(self.seg_times) else b
            if j == i - 1 and t > end + 0.4:
                continue
            card = self.cards[j]
            if card["kind"] == "hook":
                if j == i:
                    self.draw_hook(canvas, d, t, card, a, end)
            else:
                self.draw_card(canvas, t, card, a, end)
        self.draw_wipe(d, t)
        self.draw_captions(canvas, t)
        if t >= self.cta_start:
            self.draw_end(canvas, d, t)
        self.draw_label(canvas)
        return canvas

    # ---- output
    def render(self, audio_wav: Path, out_mp4: Path, log=print) -> None:
        n = int(round(self.duration * self.fps))
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.fps), "-i", "-",
            "-i", str(audio_wav),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", "160k", "-t", f"{self.duration:.3f}", "-movflags", "+faststart", str(out_mp4),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        try:
            for f in range(n):
                proc.stdin.write(self.frame(f / self.fps).tobytes())
                if f % (self.fps * 10) == 0:
                    log(f"[render] {f / self.fps:.0f}s of {self.duration:.0f}s")
        finally:
            proc.stdin.close()
            proc.wait()
        if proc.returncode:
            raise RuntimeError("ffmpeg failed to encode the video")
