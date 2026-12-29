import unittest
from unittest.mock import patch

from reviews import monitor


def card(text, path="/experience/51192/"):
    return {"path": path, "author": "Гость", "rating": "Рейтинг: 4 из 5",
            "title": "Тур & фото", "text": text}


class ReviewsTest(unittest.TestCase):
    def test_text_rating_and_id(self):
        review = monitor.parse_review(card("Всё отлично <3"))
        message, = monitor.messages("Юлия", review)
        self.assertIn("<b>Тур &amp; фото</b>", message)
        self.assertIn("Гид: Юлия\n⭐⭐⭐⭐ 4/5", message)
        self.assertIn("Всё отлично &lt;3", message)
        self.assertEqual(review["key"], monitor.parse_review(card(" Всё  отлично <3 "))["key"])
        self.assertNotEqual(review["key"], monitor.parse_review(card("Всё отлично <3", "/experience/53900/"))["key"])

    @patch.object(monitor, "save")
    @patch.object(monitor, "send_message")
    @patch.object(monitor, "collect")
    def test_baseline_is_silent_and_new_review_sent_once(self, collect, send, save):
        old, new = [monitor.parse_review(card(text)) for text in ("Старый", "Свежий")]
        state = {}
        collect.return_value = ([old["key"]], [old])
        monitor.process_guide(None, state, "Юлия", 1436356, "token", "chat")
        send.assert_not_called()
        collect.return_value = ([new["key"], old["key"]], [new, old])
        monitor.process_guide(None, state, "Юлия", 1436356, "token", "chat")
        monitor.process_guide(None, state, "Юлия", 1436356, "token", "chat")
        send.assert_called_once()
        self.assertIn("Свежий", send.call_args.args[2])
        self.assertEqual(state["1436356"]["head"][0], new["key"])
