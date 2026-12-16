import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "meeting"))

from sentences import split_sentences
from translate import parse_reply
from trim import clear_sentences, keep_ranges, shift_to_trimmed


def words(*items):
    return [{"word": w, "start": s, "end": e} for w, s, e in items]


class SentenceSplitTests(unittest.TestCase):
    def test_splits_on_sentence_punctuation(self):
        result = split_sentences(words((" Hi.", 0, 0.3), (" How", 0.4, 0.6), (" are", 0.6, 0.7), (" you?", 0.7, 1.0)))
        self.assertEqual([s["text"] for s in result], ["Hi.", "How are you?"])
        self.assertEqual((result[1]["start"], result[1]["end"]), (0.4, 1.0))

    def test_abbreviation_does_not_end_sentence(self):
        result = split_sentences(words((" Ask", 0, 0.2), (" Dr.", 0.2, 0.4), (" Lee.", 0.4, 0.6)))
        self.assertEqual([s["text"] for s in result], ["Ask Dr. Lee."])

    def test_name_initial_does_not_end_sentence(self):
        result = split_sentences(words((" Michael", 0, 0.3), (" B.", 0.3, 0.5), (" Jordan.", 0.5, 0.9)))
        self.assertEqual([s["text"] for s in result], ["Michael B. Jordan."])

    def test_long_pause_ends_sentence(self):
        result = split_sentences(words((" so", 0, 0.2), (" yeah", 0.2, 0.4), (" anyway", 3.0, 3.3)))
        self.assertEqual([s["text"] for s in result], ["so yeah", "anyway"])

    def test_long_run_on_splits_at_comma(self):
        items = [(f" w{i}", i * 1.0, i * 1.0 + 0.5) for i in range(12)] + [(" end,", 12.0, 12.5), (" more", 12.6, 13.0)]
        result = split_sentences(words(*items))
        self.assertTrue(result[0]["text"].endswith("end,"))
        self.assertEqual(result[1]["text"], "more")

    def test_sentence_clarity_is_average_word_probability(self):
        items = [
            {"word": " Hi.", "start": 0, "end": 0.3, "probability": 0.9},
            {"word": " Mm.", "start": 1, "end": 1.2, "probability": 0.1},
        ]
        result = split_sentences(items)
        self.assertEqual([round(s["clarity"], 2) for s in result], [0.9, 0.1])


class TranslateReplyTests(unittest.TestCase):
    def test_parse_reply_keeps_only_expected_ids(self):
        batch = [{"id": "s0001"}, {"id": "s0002"}]
        reply = 'Here:\n[{"id": "s0001", "translation": "你好", "vocabulary": [{"original": "g\'day", "explanation": "你好"}]},' \
                ' {"id": "s0009", "translation": "x"}]'
        result = parse_reply(reply, batch)
        self.assertEqual(list(result), ["s0001"])
        self.assertEqual(result["s0001"]["vocabulary"], [{"original": "g'day", "explanation": "你好"}])
        self.assertEqual(result["s0001"]["readThrough"], [])


class TrimTests(unittest.TestCase):
    def test_trim_drops_unclear_and_closes_long_silences(self):
        sentences = [
            {"start": 10.0, "end": 12.0, "text": "a", "clarity": 0.9},
            {"start": 12.3, "end": 13.0, "text": "b", "clarity": 0.8},  # short pause: same range
            {"start": 20.0, "end": 21.0, "text": "mumble", "clarity": 0.2},
            {"start": 40.0, "end": 41.0, "text": "c", "clarity": 0.9},  # long silence before: new range
        ]
        kept = clear_sentences(sentences)
        self.assertEqual([s["text"] for s in kept], ["a", "b", "c"])

        ranges = keep_ranges(kept)
        self.assertEqual(ranges, [[9.75, 13.25], [39.75, 41.25]])

        shifted = shift_to_trimmed(kept, ranges)
        self.assertEqual(
            [(round(s["start"], 2), round(s["end"], 2)) for s in shifted],
            [(0.25, 2.25), (2.55, 3.25), (3.75, 4.75)],
        )


if __name__ == "__main__":
    unittest.main()
