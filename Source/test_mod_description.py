import unittest

from main import prepare_mod_description
from mod_description import MAX_TEXT, preview_description


class DescriptionPreviewTests(unittest.TestCase):
    def test_heading_list_and_clickable_bbcode_link(self):
        info = {"desc_raw": "<h2>Установка 🎮</h2>[list][*]Откройте [url=https://example.com/mod]страницу[/url][/list]"}
        prepare_mod_description(info)
        self.assertIn("• Откройте страницу", info["desc"])
        self.assertIn(("Установка 🎮", "heading", None), info["preview"])
        self.assertIn(("страницу", "", "https://example.com/mod"), info["preview"])

    def test_ignores_embedded_content_and_unsafe_links(self):
        text, runs = preview_description("<script>hidden</script><iframe>hidden</iframe>"
                                         "<p><a href='file:///local'>Visible</a></p>")
        self.assertEqual(text, "Visible")
        self.assertEqual(runs, (("Visible", "", None),))

    def test_large_description_has_bounded_preview(self):
        text, runs = preview_description("a" * (MAX_TEXT + 5))
        self.assertEqual(len(text), MAX_TEXT)
        self.assertEqual(runs[-1][1], "note")
        self.assertIn("странице мода", runs[-1][0])
