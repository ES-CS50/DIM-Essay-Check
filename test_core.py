import unittest
from ai_service import parse_json_robust, apply_cascade, _snap, normalize_result


class TestCascade(unittest.TestCase):
    def test_under_70_words_a_is_zero(self):
        s = {"score_a": 1, "score_b": 2, "score_c": 1, "score_d": 1}
        r = apply_cascade(s, 50)
        self.assertEqual(r["a"], 0)
        self.assertEqual(r["total"], 0)

    def test_70_to_99_words_a_max_half(self):
        s = {"score_a": 1, "score_b": 2, "score_c": 1, "score_d": 1}
        r = apply_cascade(s, 80)
        self.assertEqual(r["a"], 0.5)
        self.assertEqual(r["total"], 4.5)

    def test_100_words_full_a_allowed(self):
        s = {"score_a": 1, "score_b": 2, "score_c": 1, "score_d": 1}
        r = apply_cascade(s, 100)
        self.assertEqual(r["a"], 1)
        self.assertEqual(r["total"], 5)

    def test_a_zero_kills_all(self):
        s = {"score_a": 0, "score_b": 2, "score_c": 1, "score_d": 1}
        r = apply_cascade(s, 120)
        self.assertEqual(r["total"], 0)

    def test_b_zero_kills_cd(self):
        s = {"score_a": 1, "score_b": 0, "score_c": 1, "score_d": 1}
        r = apply_cascade(s, 120)
        self.assertEqual(r["b"], 0)
        self.assertEqual(r["c"], 0)
        self.assertEqual(r["d"], 0)
        self.assertEqual(r["total"], 1)

    def test_invalid_score_snapped(self):
        s = {"score_a": 1.7, "score_b": 1.3, "score_c": 0.4, "score_d": 0.9}
        r = apply_cascade(s, 120)
        self.assertIn(r["a"], [0, 0.5, 1])
        self.assertIn(r["b"], [0, 1, 2])
        self.assertIn(r["c"], [0, 0.5, 1])
        self.assertIn(r["d"], [0, 0.5, 1])


class TestJson(unittest.TestCase):
    def test_plain_json(self):
        d = parse_json_robust('{"a": 1, "b": 2}')
        self.assertEqual(d["a"], 1)

    def test_fenced_json(self):
        d = parse_json_robust('```json\n{"a": 1}\n```')
        self.assertEqual(d["a"], 1)

    def test_trailing_comma(self):
        d = parse_json_robust('{"a": 1, "b": 2,}')
        self.assertEqual(d["b"], 2)

    def test_text_around_json(self):
        d = parse_json_robust('blah {"a": 5} blah')
        self.assertEqual(d["a"], 5)

    def test_missing_score_raises(self):
        with self.assertRaises(ValueError):
            normalize_result({"score_b": 1, "score_c": 1, "score_d": 1})


if __name__ == "__main__":
    unittest.main()
