from __future__ import annotations

from time import time
from typing import Any

import requests

from src.config import get_settings


def _extract_images(message: dict[str, Any]) -> list[str]:
    images = []
    for item in message.get("images", []) or []:
        image_url = item.get("image_url", {})
        url = image_url.get("url")
        if url:
            images.append(url)
    return images


class MammouthClient:
    _models_cache: dict[str, Any] = {"expires_at": 0.0, "data": []}

    def __init__(self) -> None:
        self.settings = get_settings()

    def _endpoint(self) -> str:
        base = self.settings.mammouth_api_base.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float = 0.6,
        max_tokens: int = 900,
    ) -> dict:
        if not self.settings.mammouth_api_key:
            raise RuntimeError("MAMMOUTH_API_KEY is not configured.")

        response = requests.post(
            self._endpoint(),
            headers={
                "Authorization": f"Bearer {self.settings.mammouth_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            timeout=self.settings.mammouth_timeout_seconds,
        )

        if response.status_code >= 400:
            try:
                error_body: Any = response.json()
            except Exception:
                error_body = response.text
            raise RuntimeError(f"Mammouth API error ({response.status_code}): {error_body}")

        payload = response.json()
        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected Mammouth response: {payload}") from exc

        return {
            "content": (message.get("content") or "").strip(),
            "images": _extract_images(message),
            "usage": payload.get("usage") or {},
            "raw_model": payload.get("model", model),
        }

    def list_public_models(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        now = time()
        if not force_refresh and self._models_cache["expires_at"] > now:
            return list(self._models_cache["data"])

        response = requests.get(
            self.settings.mammouth_public_models_url,
            headers={"Accept": "application/json"},
            timeout=min(self.settings.mammouth_timeout_seconds, 20),
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Mammouth public models error ({response.status_code}): {response.text}")

        payload = response.json()
        models = self._normalize_public_models(payload)
        self._models_cache = {"expires_at": now + 300, "data": models}
        return list(models)

    def _normalize_public_models(self, payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            raw_items = payload
        elif isinstance(payload, dict):
            raw_items = payload.get("data") or payload.get("models") or payload.get("items") or []
        else:
            raw_items = []

        models: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or item.get("name") or "").strip()
            if not model_id:
                continue
            models.append(item | {"id": model_id})
        return models
