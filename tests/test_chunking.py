import unittest

from evidence_ai.chunking import chunk_markdown


class ChunkingTests(unittest.TestCase):
    def test_chunks_keep_section_and_page_provenance(self):
        markdown = """<!-- pdf-page: 1 -->
# Method

The method predicts relative depth from a single image.

<!-- pdf-page: 2 -->
The loss contains a scale-invariant term.

<!-- pdf-page: 3 -->
# Experiments

Results are reported on NYU Depth V2.
"""
        chunks = chunk_markdown(markdown, max_tokens=30, overlap_tokens=0)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(chunks[0].section, "Method")
        self.assertEqual(chunks[0].page_from, 1)
        self.assertTrue(all(chunk.page_from >= 1 for chunk in chunks))
        self.assertEqual(chunks[-1].section, "Experiments")
        self.assertEqual(chunks[-1].page_to, 3)

    def test_text_before_first_page_marker_is_not_misattributed(self):
        chunks = chunk_markdown("Preface\n\n<!-- pdf-page: 4 -->\nActual text")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].page_from, 4)
        self.assertNotIn("Preface", chunks[0].text)


if __name__ == "__main__":
    unittest.main()
