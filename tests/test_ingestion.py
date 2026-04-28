import unittest

from src.ingestion import _PdfTextBlock, _group_pdf_blocks_by_layout, _sanitize_text_for_embedding


class IngestionPdfParsingTest(unittest.TestCase):
    def test_sanitize_text_normalizes_bullets(self):
        text = "Software\n• Python\n▪SQL\n– LangChain\nTools • Docker"

        result = _sanitize_text_for_embedding(text)

        self.assertIn("- Python", result)
        self.assertIn("- SQL", result)
        self.assertIn("- LangChain", result)
        self.assertIn("Tools\n- Docker", result)

    def test_group_pdf_blocks_keeps_columns_separate(self):
        blocks = [
            _PdfTextBlock(20, 20, 580, 60, "Max Mustermann"),
            _PdfTextBlock(30, 100, 210, 130, "Software-Kenntnisse"),
            _PdfTextBlock(30, 140, 210, 170, "- Python\n- SQL"),
            _PdfTextBlock(270, 90, 560, 130, "Werdegang"),
            _PdfTextBlock(270, 140, 560, 190, "2022 bis heute Data Engineer"),
        ]

        groups = _group_pdf_blocks_by_layout(blocks, page_width=600)

        self.assertEqual([name for name, _items in groups], ["full_width", "left_column", "right_column"])
        self.assertEqual([block.text for block in groups[1][1]], ["Software-Kenntnisse", "- Python\n- SQL"])
        self.assertEqual([block.text for block in groups[2][1]], ["Werdegang", "2022 bis heute Data Engineer"])

    def test_group_pdf_blocks_keeps_single_column_reading_order(self):
        blocks = [
            _PdfTextBlock(40, 120, 540, 150, "Berufserfahrung"),
            _PdfTextBlock(40, 80, 540, 110, "Profil"),
        ]

        groups = _group_pdf_blocks_by_layout(blocks, page_width=600)

        self.assertEqual([name for name, _items in groups], ["full_width"])
        self.assertEqual([block.text for block in groups[0][1]], ["Profil", "Berufserfahrung"])


if __name__ == "__main__":
    unittest.main()
