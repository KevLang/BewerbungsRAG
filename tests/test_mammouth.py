import unittest
from types import SimpleNamespace
from unittest.mock import patch

from requests import Timeout

from src.mammouth import MammouthAPIError, MammouthClient


class FakeResponse:
    def __init__(self, status_code, text="", reason="Bad Gateway", payload=None):
        self.status_code = status_code
        self.text = text
        self.reason = reason
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class MammouthClientTest(unittest.TestCase):
    def test_request_exception_is_mapped_to_runtime_error(self):
        client = MammouthClient()
        client.settings = SimpleNamespace(
            mammouth_api_base="https://example.invalid/v1",
            mammouth_api_key="test-key",
            mammouth_timeout_seconds=1,
        )

        with patch("src.mammouth.sleep"), patch("src.mammouth.requests.post", side_effect=Timeout("timed out")):
            with self.assertRaisesRegex(RuntimeError, "Mammouth API request failed"):
                client._post_chat_completion({"model": "test", "messages": []})

    def test_gateway_html_error_is_sanitized_and_marked_transient(self):
        client = MammouthClient()
        client.settings = SimpleNamespace(
            mammouth_api_base="https://example.invalid/v1",
            mammouth_api_key="test-key",
            mammouth_timeout_seconds=1,
        )
        html = "<html><body><h1>502 Bad Gateway</h1><center>cloudflare</center></body></html>"

        with patch("src.mammouth.sleep"), patch(
            "src.mammouth.requests.post",
            return_value=FakeResponse(502, html, reason="Bad Gateway"),
        ):
            with self.assertRaises(MammouthAPIError) as context:
                client._post_chat_completion({"model": "test", "messages": []})

        self.assertTrue(context.exception.transient)
        self.assertEqual(context.exception.status_code, 502)
        self.assertIn("Gateway-/Provider-Fehler", str(context.exception))
        self.assertNotIn("<html>", str(context.exception))


if __name__ == "__main__":
    unittest.main()
