"""Quick checks that don't need ffmpeg or the internet. Run: python -m unittest -v"""
import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from studio.config import get_brand, load_config
from studio.make import parse_issue
from studio.render import caption_chunks, count_up
from studio.script import build_script, make_card
from studio.tts import place_words, speakable

ISSUE_BODY = """### Headline

Bills clinch the AFC East

### Key facts (one per line)

Buffalo beat Miami 31-17 on Sunday.
Josh Allen threw for 312 yards.

### Your own script (optional)

_No response_

### Article link (optional)

_No response_

### Page

pressbox
"""


class Basics(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_issue_form(self):
        f = parse_issue({"issue": {"number": 7, "title": "🎬 [sportspicks1024] Bills clinch", "body": ISSUE_BODY}})
        self.assertEqual(f["headline"], "Bills clinch the AFC East")
        self.assertEqual(f["facts"].splitlines()[1], "Josh Allen threw for 312 yards.")
        self.assertEqual(f["script"], "")
        self.assertEqual(f["brand"], "sportspicks1024")  # the title tag from the phone page wins

    def test_cards(self):
        self.assertEqual(make_card("The deal is worth up to $503 million.", 0)["value"], "$503M")
        self.assertEqual(make_card("A 10-year extension.", 0)["value"], "10 YEARS")
        self.assertEqual(make_card("Buffalo beat Miami 31-17.", 0)["value"], "31-17")
        self.assertEqual(make_card("Through the 2031 season.", 0)["value"], "2031 SEASON")

    def test_template_never_adds_facts(self):
        brand = get_brand(self.cfg, "pressbox")
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            s = build_script("Bills clinch the AFC East", ["Buffalo beat Miami 31-17."], "", "", brand, self.cfg)
        texts = [x["text"] for x in s["segments"]]
        self.assertEqual(s["source"], "template")
        self.assertIn("Buffalo beat Miami 31-17.", texts)
        self.assertEqual(s["segments"][-1]["kind"], "cta")

    def test_avoid_words_flagged(self):
        brand = get_brand(self.cfg, "sportspicks1024")
        s = build_script("Big parlay night", [], "This parlay hit. Follow us.", "", brand, self.cfg)
        self.assertIn("parlay", s["flagged_words"])

    def test_speakable(self):
        brand = get_brand(self.cfg, "sportspicks1024")
        self.assertIn("503 million dollars", speakable("$503 million", brand))
        self.assertIn("Sports Picks ten twenty-four", speakable("Follow SPORTS.PICKS1024", brand))

    def test_word_timing_mapping(self):
        spoken = [("503", 1.0, 1.4), ("million", 1.4, 1.8), ("dollars", 1.8, 2.3)]
        out = place_words(["$503M"], spoken, 1.0, 2.3)
        self.assertAlmostEqual(out[0][1], 1.0)
        self.assertAlmostEqual(out[0][2], 2.3)
        est = place_words(["one", "two"], None, 0, 2)
        self.assertAlmostEqual(est[-1][2], 2)

    def test_count_up_and_chunks(self):
        self.assertEqual(count_up("$503M", 1), "$503M")
        self.assertTrue(count_up("$503M", 0.1).startswith("$"))
        words = [{"word": w, "start": i * 0.3, "end": i * 0.3 + 0.3, "seg": 0} for i, w in enumerate("a b c d e.".split())]
        self.assertEqual(len(caption_chunks(words)), 2)

    def test_edge_engine_parsing(self):
        """Fakes the Edge voice service to check word timings are read correctly."""
        from studio import tts

        class FakeComm:
            def __init__(self, *a, **k):
                pass

            async def stream(self):
                yield {"type": "WordBoundary", "offset": 1_000_000, "duration": 3_000_000, "text": "Hello"}
                yield {"type": "audio", "data": b"\0" * 2000}

        fake = types.SimpleNamespace(Communicate=FakeComm)
        with mock.patch.dict(sys.modules, {"edge_tts": fake}), mock.patch.object(tts, "to_wav"):
            words = tts._edge("Hello", self.cfg, Path("/tmp/hvs_test_edge.wav"))
        self.assertEqual(words, [("Hello", 0.1, 0.4)])


if __name__ == "__main__":
    unittest.main()
