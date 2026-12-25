# -*- coding: utf-8 -*-
"""核心模块单元测试：python -m unittest discover -s tests"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from star_kg.genetic import ga_search, sequence_prior_score  # noqa: E402
from star_kg.kg import KG  # noqa: E402
from star_kg.llm import orient_seq  # noqa: E402
from star_kg.qa import abstract_template, infer_qtype, lexical_prior  # noqa: E402
from star_kg.search import astar_search, beam_search, mcts_search  # noqa: E402


def toy_kg() -> KG:
    kg = KG()
    kg.add("FilmA", "directed_by", "DirX")
    kg.add("FilmA", "starred_actors", "Act1")
    kg.add("FilmA", "has_genre", "Drama")
    kg.add("FilmB", "directed_by", "DirX")
    kg.add("FilmB", "starred_actors", "Act2")
    kg.add("FilmB", "has_genre", "Comedy")
    kg.add("FilmC", "directed_by", "DirY")
    kg.add("FilmC", "starred_actors", "Act1")
    kg.add("FilmC", "has_genre", "Action")
    kg.finalize()
    return kg


class TestKG(unittest.TestCase):
    def test_inverse_step(self):
        kg = toy_kg()
        self.assertEqual(kg.step("DirX", "directed_by^-1"), {"FilmA", "FilmB"})
        self.assertEqual(kg.step("FilmA", "directed_by"), {"DirX"})

    def test_execute_seq(self):
        kg = toy_kg()
        self.assertEqual(kg.execute_seq("Act1", ["starred_actors^-1", "directed_by"]), {"DirX", "DirY"})

    def test_shortest_seq_to_gold(self):
        kg = toy_kg()
        seqs = kg.shortest_seq_to_gold("Act1", {"DirX", "DirY"}, max_hop=2)
        self.assertTrue(all(len(s) == 2 for s in seqs))
        self.assertIn(("starred_actors^-1", "directed_by"), seqs)


class TestQA(unittest.TestCase):
    def test_template_and_qtype(self):
        q = "Which person directed the movies starred by [John Krasinski]"
        self.assertEqual(abstract_template(q), "which person directed the movies starred by [e]")
        self.assertEqual(infer_qtype(q), "person")

    def test_lexical_prior_direction(self):
        p = lexical_prior("what does [e] star in")
        self.assertGreater(p["starred_actors^-1"], p["starred_actors"])
        p2 = lexical_prior("who directed the movie [e]")
        self.assertGreater(p2["directed_by"], p2["directed_by^-1"])


class TestLLMOrient(unittest.TestCase):
    def test_orient_person(self):
        self.assertEqual(orient_seq(["starred_actors"], "person", hop=1), ["starred_actors^-1"])

    def test_orient_movie(self):
        self.assertEqual(orient_seq(["starred_actors"], "movie", hop=1), ["starred_actors"])

    def test_orient_chain_and_truncate(self):
        seq = orient_seq(["starred_actors", "directed_by"], "person", hop=2)
        self.assertEqual(seq, ["starred_actors^-1", "directed_by"])
        seq2 = orient_seq(["has_genre", "has_tags"], "movie", hop=1)
        self.assertEqual(seq2, ["has_genre"])


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.kg = toy_kg()
        self.prior = {"starred_actors^-1": 0.6, "directed_by": 0.3, "has_genre": 0.05}

    def _answers(self, res):
        return [a["answer"] for a in res["answers"]]

    def test_beam(self):
        r = beam_search(self.kg, "Act1", 2, self.prior, "person")
        self.assertIn("DirX", self._answers(r))

    def test_astar(self):
        r = astar_search(self.kg, "Act1", 2, self.prior, "person")
        self.assertIn("DirX", self._answers(r))

    def test_mcts(self):
        r = mcts_search(self.kg, "Act1", 2, self.prior, "person", simulations=20, branch=3, seed=1)
        self.assertIn("DirX", self._answers(r))

    def test_ga(self):
        p = {**{r: 0.01 for r in ["directed_by", "written_by", "starred_actors", "release_year", "has_genre", "has_tags", "in_language", "has_imdb_rating", "has_imdb_votes"]},
             **{r + "^-1": 0.01 for r in ["directed_by"]}, "starred_actors^-1": 0.7}
        r = ga_search(self.kg, "Act1", 2, p, "person", pop_size=12, generations=8, seed=2)
        self.assertEqual(len(r["best_seq"]), 2)
        self.assertGreaterEqual(max(e["fitness"] for e in r["elite_seqs"]), 0.0)
        self.assertGreater(sequence_prior_score(["starred_actors^-1"], p), 0.5)


if __name__ == "__main__":
    unittest.main()


class TestOptimizationModules(unittest.TestCase):
    """覆盖后续迭代新增的机制：自环过滤、相似度门控、证据路径、校准器与统计检验。"""

    def test_reachable_without_revisit(self):
        from star_kg.pipeline import StarKG

        sk = object.__new__(StarKG)
        sk.kg = toy_kg()
        simple = sk._reachable_without_revisit("FilmA", ["starred_actors", "starred_actors^-1", "has_genre"])
        # FilmC 通过 Act1 -> FilmC -> Action 可达；FilmA 自身的 Drama 属于自环派生答案，应被排除
        self.assertIn("Action", simple)
        self.assertNotIn("Drama", simple)

    def test_paths_for_seq_avoid_revisit(self):
        from star_kg.pipeline import paths_for_seq

        paths = paths_for_seq(toy_kg(), "FilmA", ["starred_actors", "starred_actors^-1", "has_genre"], "genre", avoid_revisit=True)
        self.assertTrue(paths)
        for _seq, ents, _sc in paths:
            self.assertNotIn("FilmA", ents[1:-1])

    def test_retrieval_similarity_gate(self):
        import json as _json
        import os as _os
        import tempfile

        from star_kg.retrieval import TemplateRetriever

        mem = [
            {"hop": 1, "template": "who directed the movie [e]", "seq": ["directed_by"], "all_seqs": [["directed_by"]],
             "qtype": "person", "example": "who directed the movie [X]", "n_answers": 1},
            {"hop": 1, "template": "what genre is the film [e]", "seq": ["has_genre"], "all_seqs": [["has_genre"]],
             "qtype": "genre", "example": "what genre is the film [X]", "n_answers": 1},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = _os.path.join(td, "mem.json")
            with open(p, "w", encoding="utf-8") as f:
                _json.dump(mem, f)
            r = TemplateRetriever(p)
            prior = {k: 1.0 / 18 for k in __import__("star_kg.kg", fromlist=["RELATIONS"]).RELATIONS}
            adj, ev = r.adjust_prior("who directed the movie [e]", prior, min_sim=0.80)
            self.assertIsNotNone(ev)
            adj2, ev2 = r.adjust_prior("zzzz qqqq unrelated words [e]", prior, min_sim=0.80)
            self.assertIsNone(ev2)
            self.assertEqual(adj2, prior)

    def test_calibrator_and_metrics(self):
        import numpy as np

        from star_kg.retrieval import LogisticCalibrator, ece_score, selective_accuracy

        X = np.array([[2.0, 0.0]] * 40 + [[0.0, 2.0]] * 40)
        y = np.array([1.0] * 40 + [0.0] * 40)
        cal = LogisticCalibrator(l2=0.1).fit(X, y)
        p = cal.predict(X)
        self.assertGreater(p[:40].mean(), 0.8)
        self.assertLess(p[40:].mean(), 0.2)
        self.assertLessEqual(ece_score(p, y, 5), 0.05)
        acc, _thr, _rec = selective_accuracy([0.9, 0.8, 0.1], [1, 0, 0], 2 / 3)
        self.assertAlmostEqual(acc, 0.5)

    def test_mcnemar_exact(self):
        import sys as _sys

        _sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import statistical_tests as st

        self.assertAlmostEqual(st.mcnemar_exact(0, 5), 0.0625)
        self.assertEqual(st.mcnemar_exact(0, 0), 1.0)
        self.assertLess(st.mcnemar_exact(20, 0), 1e-4)
