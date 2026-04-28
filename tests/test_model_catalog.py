import unittest
from unittest.mock import patch

from src.auth import AuthUser
from src.model_catalog import ModelSpec, list_models_for_user, preferred_heatload_model_id


class ModelCatalogTest(unittest.TestCase):
    def test_heatload_prefers_configured_priority_model_when_available(self):
        specs = [
            ModelSpec(id="gpt-4.1-mini", label="GPT 4.1 Mini", mode="chat", description=""),
            ModelSpec(id="gpt-5.2", label="GPT 5.2", mode="chat", description=""),
            ModelSpec(id="gpt-4o", label="GPT 4o", mode="chat", description=""),
        ]

        self.assertEqual(preferred_heatload_model_id(specs), "gpt-5.2")

    def test_heatload_model_list_excludes_image_generation_models(self):
        user = AuthUser("heizlast", "Heizlast", "hash", "heizlast")
        specs = [
            ModelSpec(id="gpt-5.2", label="GPT 5.2", mode="chat", description=""),
            ModelSpec(id="image-model", label="Image", mode="image", description=""),
        ]

        with patch("src.model_catalog.get_model_catalog", return_value=specs):
            result = list_models_for_user(user)

        ids = [item["id"] for item in result]
        self.assertIn("gpt-5.2", ids)
        self.assertNotIn("image-model", ids)


if __name__ == "__main__":
    unittest.main()
