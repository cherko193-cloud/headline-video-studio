# Headline Video Studio 🎬

Type a sports headline on your phone. A few minutes later you get a **60-second vertical MP4**
(1080×1920, ready for TikTok, Reels and Shorts) with:

- **Narration** read by a natural voice (free by default, ElevenLabs optional)
- **Animated graphics**: breaking-news open, sliding stat cards with counting numbers, transitions, follow card
- **Captions** burned in word by word, with the spoken word highlighted, plus an `.srt` file
- **A caption and hashtags** ready to paste when you post
- **Automatic MP4 export** to the repository's Releases page, linked right on your request

Everything runs on GitHub. There's nothing to install on your phone and nothing to host.

---

## How you use it (phone)

1. Open your studio page: `https://<your-username>.github.io/headline-video-studio/`
   (In Safari, tap **Share → Add to Home Screen** so it opens like an app.)
2. Pick the page (**PRESSBOX DAILY** or **SPORTS.PICKS1024**), type the headline and a few key facts.
3. Tap **Make my video**. GitHub opens with the request filled in. Tap **Create** / **Submit new issue**.
4. Wait 3 to 5 minutes. The request gets a comment with **Download the MP4**, a thumbnail and the caption.
   The video also appears under **My videos** on the studio page.
5. Save the MP4 to Photos and post it.

No studio page? The GitHub app works too: open the repository → **Issues → New issue → 🎬 Make a video**.

**Redo a video:** edit the request (fix the headline, facts or script), then comment `/remake`.

### Three ways the script gets written

| You give it | What happens | Cost |
|---|---|---|
| Headline + key facts | Built-in template reads your headline and facts, then asks viewers for their take. It never makes up facts, so fewer facts means a shorter video. | Free |
| Your own script | Read word for word. Tip: ask the Gemini app for "a 150-word, 60-second sports news script about …" and paste it. About 150 words fills 60 seconds. | Free |
| Headline + facts + article link, with a Gemini key | Gemini writes a full ~60-second script using only the facts you gave and the article, with stat cards. | Google AI Studio free tier (has daily limits) |

Numbers in the facts (scores, `$503 million`, `10-year`, `312 yards`) become big animated stat cards.

---

## One-time setup

1. **Turn on the studio page:** repository **Settings → Pages → Build and deployment → Deploy from a branch →
   `main` / `/docs` → Save**. The address shows at the top of that screen after a minute.
2. **Allow Actions to write releases:** **Settings → Actions → General → Workflow permissions → Read and write**.
   (The workflow asks for this itself, but some accounts default to read-only.)
3. **Optional, better scripts:** get a free key at [aistudio.google.com](https://aistudio.google.com/apikey), then
   **Settings → Secrets and variables → Actions → New repository secret**, name `GEMINI_API_KEY`.
4. **Optional, premium voice:** add your ElevenLabs key as a secret named `ELEVENLABS_API_KEY`.
   The voice is set in `config.yml` (default: "Adam"). Each 60-second video uses roughly 900 to 1,000
   characters of your ElevenLabs credits.

Only you (the owner) and collaborators can start a video, even if the repository is public.

## Changing the look

Edit `config.yml` on github.com (tap the pencil icon):

- `brands:` names, handles, colors, the follow line and hashtags for each page. Add a new page by copying a block.
- `voice:` which voice and how fast.
- `avoid_words:` words the writer stays away from (gambling terms by default). If one slips into a script,
  the request comment warns you.
- `video:` length limit, music on/off and music volume.

## What it costs

- **GitHub:** free for a public repository (Actions minutes and Pages are free). A private repository gets
  2,000 free Actions minutes a month (each video uses about 3 to 5), but the studio page on a private
  repository needs a paid GitHub plan. On a private repository you can still use the GitHub app's
  **New issue → 🎬 Make a video** form for free.
- **Voice:** free by default (Microsoft Edge neural voice; if that service is down, a free offline voice takes over).
  ElevenLabs is optional and uses your plan's credits.
- **Script writer:** free by default. Gemini is optional; its free tier has daily limits that should cover a few videos a day.
- **Music:** made by the app itself, so there's nothing to license.

## Notes

- The Edge voice is a free Microsoft service that the app uses without an account. If it ever stops working,
  the offline voice keeps videos coming, or add an ElevenLabs key.
- The app only states facts you typed, pasted or linked. Check the script before posting.
- Fonts: Inter (SIL Open Font License), see `assets/fonts/`.

## Running it on a computer (optional)

```bash
pip install -r requirements.txt   # also needs ffmpeg
python -m studio.make --headline "Bills clinch the AFC East" --facts "Buffalo beat Miami 31-17 on Sunday." --out out
python -m unittest -v
```
