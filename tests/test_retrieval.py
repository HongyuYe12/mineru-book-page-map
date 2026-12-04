import unittest

from evidence_ai.answering import generate_answer
from evidence_ai.config import Settings
from evidence_ai.retrieval import RetrievedChunk, reciprocal_rank_fusion, should_refuse


def result(score: float = 0.9) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id="0f55cf56-09ff-4727-9209-77be7cd2a01d",
        document_id="62ad4516-f499-4802-a2e3-2bacc7f7aa11",
        document="Depth Paper",
        section="Method",
        page_from=3,
        page_to=3,
        text="The scale invariant loss improves monocular depth estimation.",
        score=score,
    )


class RetrievalTests(unittest.TestCase):
    def test_rrf_rewards_items_found_by_both_retrievers(self):
        scores = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])
        self.assertGreater(scores["b"], scores["a"])
        self.assertGreater(scores["b"], scores["c"])

    def test_refuses_when_there_is_no_evidence(self):
        refused, reason, confidence = should_refuse("unknown", [], 0.52)
        self.assertTrue(refused)
        self.assertIsNotNone(reason)
        self.assertEqual(confidence, 0.0)

    def test_without_llm_returns_cited_extractive_evidence(self):
        generated = generate_answer(
            "What improves depth estimation?",
            [result()],
            Settings(llm_base_url="", llm_model=""),
        )
        self.assertEqual(generated.cited_indexes, [1])
        self.assertIn("[S1]", generated.text)


if __name__ == "__main__":
    unittest.main()
