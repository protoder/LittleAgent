"""Google Gemini: очередь аккаунтов."""
import json
import ssl
import unittest
from unittest import mock

from littleagent import netio
from littleagent.errors import AuthError
from littleagent.models.base import is_retryable
from littleagent.secrets import MemoryBackend
from littleagent.services import Services


class Gemini(unittest.TestCase):
    def setUp(self):
        self.svc = Services(MemoryBackend())
        for n, key in ((1, "KEY-ONE-111"), (2, "KEY-TWO-222"), (5, "KEY-FIVE-555")):
            self.svc.set_key("gemini", key, n)

    def test_accounts_take_turns_across_models_and_skip_empty(self):
        used, urls = [], []

        def post(url, body, **kw):
            used.append(kw["headers"]["Authorization"].split()[1])
            urls.append(url)
            return netio.Response(200, json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode(), {})

        with mock.patch("littleagent.netio.post_json", post):
            a = self.svc.make_model("gemini")
            for _ in range(2):
                a.chat_retry("", "q", 0, 10)
            b = self.svc.make_model("gemini")  # очередь продолжается
            for _ in range(2):
                b.chat_retry("", "q", 0, 10)
        self.assertEqual(used, ["KEY-ONE-111", "KEY-TWO-222", "KEY-FIVE-555", "KEY-ONE-111"])
        self.assertTrue(urls[0].endswith("/v1beta/openai/chat/completions"))

    def test_bad_key_names_its_account(self):
        def post(url, body, **kw):
            return netio.Response(401, b'[{"error": {"message": "bad key"}}]', {})

        with mock.patch("littleagent.netio.post_json", post), self.assertRaises(AuthError) as cm:
            self.svc.make_model("gemini").chat_retry("", "q", 0, 10)
        self.assertIn("Аккаунт 1", str(cm.exception))
        self.assertIn("bad key", str(cm.exception))

    def test_tls_break_shows_reason_and_is_retryable(self):
        err = netio.translate_net_error(ssl.SSLError("UNEXPECTED_EOF_WHILE_READING"))
        self.assertIn("UNEXPECTED_EOF_WHILE_READING", str(err))
        self.assertTrue(is_retryable(err))


if __name__ == "__main__":
    unittest.main()
