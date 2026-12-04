import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules" / "ai_assistant"))
from ai_assistant import providers  # noqa: E402

FAKE_KEY = "sk-" + "Test" * 12
SELLER = f"""Ваш API-ключ:
{FAKE_KEY}

Пакет: 2 000 000 токенов
OpenAI Base URL: https://example-reseller.test/v1
Anthropic Base URL: https://example-reseller.test
Остаток токенов и настройка: https://example-reseller.test/portal/#abc"""


def fake(table):
    """attempt() that answers from {(provider, base): models or HTTP status}."""
    def attempt(provider, key, base):
        result = table.get((provider.key, base))
        if isinstance(result, list):
            return result
        raise providers._Attempt(result or 404, f"status {result or 404}")
    return attempt


class ConnectionTests(unittest.TestCase):
    def test_seller_message_gives_key_and_openai_address(self):
        key, url = providers.parse_credentials(SELLER)
        self.assertEqual(key, FAKE_KEY)
        self.assertEqual(url, "https://example-reseller.test/v1")
        self.assertEqual(providers.parse_credentials("  sk-ant-abcdefghijklmnopqrstuv \n"),
                         ("sk-ant-abcdefghijklmnopqrstuv", ""))

    def test_service_is_recognised_by_trying(self):
        found = providers.detect_connection("sk-ant-" + "x" * 30, "", fake({("anthropic", ""): ["claude-sonnet-5-5"]}))
        self.assertEqual(found.provider.key, "anthropic")
        base = "https://example-reseller.test/v1"
        found = providers.detect_connection(FAKE_KEY, base, fake({("compatible", base): ["gpt-5", "claude-sonnet-4-5"]}))
        self.assertEqual((found.provider.key, found.base_url), ("compatible", base))
        self.assertEqual(providers.pick_model(found.models, found.provider), "claude-sonnet-4-5")
        # An address without /v1 still works; so does a reseller with only the Anthropic format.
        found = providers.detect_connection("k" * 20, "example.test",
                                            fake({("anthropic", "https://example.test/v1"): ["claude-x"]}))
        self.assertEqual((found.provider.key, found.base_url), ("anthropic", "https://example.test/v1"))

    def test_errors_tell_what_to_do(self):
        with self.assertRaises(providers.ChatError) as caught:
            providers.detect_connection(FAKE_KEY, "", fake({("openai", ""): 401}))
        self.assertIn("Base URL", str(caught.exception))
        with self.assertRaises(providers.ChatError) as caught:
            providers.detect_connection(FAKE_KEY, "https://x.test/v1", fake({("compatible", "https://x.test/v1"): 401}))
        self.assertIn("не принял ключ", str(caught.exception))
        with self.assertRaises(providers.ChatError):
            providers.detect_connection("sk-abc def", "")


if __name__ == "__main__":
    unittest.main()
