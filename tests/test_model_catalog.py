import unittest
from unittest.mock import patch

from src.auth import AuthUser
from src.model_catalog import ModelSpec, list_models_for_user, preferred_heatload_model_id, resolve_heatload_model_id


class ModelCatalogTest(unittest.TestCase):
    def test_heatload_prefers_stable_vision_default_when_available(self):
        specs = [
            ModelSpec(id="gpt-4.1-mini", label="GPT 4.1 Mini", mode="chat", description="", supports_vision=True, vision_tier="eco"),
            ModelSpec(id="gpt-5.2", label="GPT 5.2", mode="chat", description="", supports_vision=True, vision_tier="standard"),
            ModelSpec(id="gpt-4o", label="GPT 4o", mode="chat", description="", supports_vision=True, vision_tier="standard"),
        ]

        self.assertEqual(preferred_heatload_model_id(specs), "gpt-4o")

    def test_heatload_model_list_excludes_non_vision_and_image_generation_models(self):
        user = AuthUser("heizlast", "Heizlast", "hash", "heizlast")
        specs = [
            ModelSpec(id="text-only", label="Text Only", mode="chat", description=""),
            ModelSpec(id="gpt-4o", label="GPT 4o", mode="chat", description="", supports_vision=True, vision_tier="standard"),
            ModelSpec(id="image-model", label="Image", mode="image", description=""),
        ]

        with patch("src.model_catalog.get_model_catalog", return_value=specs):
            result = list_models_for_user(user)

        ids = [item["id"] for item in result]
        self.assertIn("gpt-4o", ids)
        self.assertNotIn("text-only", ids)
        self.assertNotIn("image-model", ids)

    def test_heatload_model_list_is_group_sorted_by_vision_tier(self):
        user = AuthUser("heizlast", "Heizlast", "hash", "heizlast")
        specs = [
            ModelSpec(id="gpt-4o-mini", label="GPT 4o Mini", mode="chat", description="", supports_vision=True, vision_tier="eco"),
            ModelSpec(id="gpt-4o", label="GPT 4o", mode="chat", description="", supports_vision=True, vision_tier="standard"),
            ModelSpec(id="gemini-3.1-pro-preview", label="Gemini Pro", mode="chat", description="", supports_vision=True, vision_tier="flagship"),
        ]

        with patch("src.model_catalog.get_model_catalog", return_value=specs):
            result = list_models_for_user(user)

        self.assertEqual([item["vision_tier"] for item in result], ["flagship", "standard", "eco"])

    def test_heatload_resolver_rejects_saved_non_vision_model(self):
        specs = [
            ModelSpec(id="text-only", label="Text Only", mode="chat", description=""),
            ModelSpec(id="gpt-4o", label="GPT 4o", mode="chat", description="", supports_vision=True, vision_tier="standard"),
        ]

        self.assertEqual(resolve_heatload_model_id("text-only", specs), "gpt-4o")


if __name__ == "__main__":
    unittest.main()
