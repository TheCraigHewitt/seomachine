import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data_sources" / "modules"))

from content_scrubber import ContentScrubber  # noqa: E402


def scrub(content: str) -> str:
    return ContentScrubber().scrub(content)[0]


class ScrubProseTest(unittest.TestCase):
    def test_removes_watermarks_and_replaces_emdashes(self):
        cleaned = scrub("Here's a test​ sentence with an em-dash—it should go.\n")
        self.assertNotIn("​", cleaned)
        self.assertNotIn("—", cleaned)

    def test_collapses_double_spaces_between_words(self):
        self.assertEqual(scrub("one  two\n"), "one two\n")

    def test_removes_space_before_punctuation(self):
        self.assertEqual(scrub("Hello , world !\n"), "Hello, world!\n")

    def test_joins_spaced_out_file_extension(self):
        self.assertEqual(scrub("Open file . png now\n"), "Open file.png now\n")

    def test_reports_ai_phrase_stats(self):
        _, stats = ContentScrubber().scrub("We leverage tools.\n")
        self.assertEqual(stats["ai_phrases_replaced"], 1)


class PreserveStructureTest(unittest.TestCase):
    def assertUnchanged(self, content: str):
        self.assertEqual(scrub(content), content)

    def test_fenced_code_block_is_untouched(self):
        self.assertUnchanged(
            "Intro.\n\n```typescript\nconst config = {\n  status: \"active\",\n"
            "  retries: 3 , // spacing kept\n};\nconst name = user?.name ?? \"Anonymous\";\n```\n"
        )

    def test_tilde_fence_and_dashes_in_code_are_untouched(self):
        self.assertUnchanged("~~~\nlabel = 'a—b'  # keep\n~~~\n")

    def test_inline_code_is_untouched(self):
        self.assertUnchanged("Use `a ?? b` or `x  ,  y` here.\n")

    def test_frontmatter_is_untouched(self):
        self.assertUnchanged(
            "---\ntitle: A—B\nInternal Links:\n  - /one/\n  - /two/\n---\n\nBody.\n"
        )

    def test_nested_list_indentation_is_kept(self):
        self.assertUnchanged("- parent\n  - child\n    - grandchild\n")

    def test_markdown_hard_line_break_is_kept(self):
        self.assertUnchanged("Line one  \nLine two\n")

    def test_dot_prefixed_names_in_prose_are_kept(self):
        self.assertUnchanged("See when and how to use .d.ts files and your .env file.\n")

    def test_punctuation_on_next_line_is_not_pulled_up(self):
        self.assertUnchanged("A list\n: definition\n")

    def test_prose_around_code_is_still_scrubbed(self):
        cleaned = scrub("Before—after.\n\n```\nkeep—this\n```\n\nAgain—here.\n")
        self.assertIn("keep—this", cleaned)
        self.assertEqual(cleaned.count("—"), 1)


if __name__ == "__main__":
    unittest.main()
