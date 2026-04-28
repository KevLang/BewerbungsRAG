import unittest
from types import SimpleNamespace
from unittest.mock import patch

from requests import Timeout

from src.mammouth import MammouthClient


class MammouthClientTest(unittest.TestCase):
    def test_request_exception_is_mapped_to_runtime_error(self):
        client = MammouthClient()
        client.settings = SimpleNamespace(
            mammouth_api_base="https://example.invalid/v1",
            mammouth_api_key="test-key",
            mammouth_timeout_seconds=1,
        )

        with patch("src.mammouth.requests.post", side_effect=Timeout("timed out")):
            with self.assertRaisesRegex(RuntimeError, "Mammouth API request failed"):
                client._post_chat_completion({"model": "test", "messages": []})


if __name__ == "__main__":
    unittest.main()
