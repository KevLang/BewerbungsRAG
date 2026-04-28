from __future__ import annotations

"""Thin Mammouth API client for chat, OCR and model discovery."""

import json
from time import time
from typing import Any

import requests
from requests import RequestException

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
    # Cache the public model list briefly to avoid repeated catalog requests on
    # every page load.
    _models_cache: dict[str, Any] = {"expires_at": 0.0, "data": []}

    def __init__(self) -> None:
        self.settings = get_settings()

    def _endpoint(self) -> str:
        base = self.settings.mammouth_api_base.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _post_chat_completion(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.settings.mammouth_api_key:
            raise RuntimeError("MAMMOUTH_API_KEY is not configured.")

        try:
            response = requests.post(
                self._endpoint(),
                headers={
                    "Authorization": f"Bearer {self.settings.mammouth_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.settings.mammouth_timeout_seconds,
            )
        except RequestException as exc:
            raise RuntimeError(f"Mammouth API request failed: {exc}") from exc

        if response.status_code >= 400:
            try:
                error_body: Any = response.json()
            except Exception:
                error_body = response.text
            raise RuntimeError(f"Mammouth API error ({response.status_code}): {error_body}")

        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"Mammouth API returned invalid JSON: {response.text[:500]}") from exc

    @staticmethod
    def _extract_text_content(message: dict[str, Any]) -> str:
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = str(item.get("text") or "").strip()
                    if text:
                        parts.append(text)
            return "\n".join(parts).strip()
        return ""

    def chat(
        self,
        messages: list[dict[str, Any]],
        model: str,
        temperature: float = 0.6,
        max_tokens: int = 900,
    ) -> dict:
        payload = self._post_chat_completion(
            {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected Mammouth response: {payload}") from exc

        return {
            "content": self._extract_text_content(message),
            "images": _extract_images(message),
            "usage": payload.get("usage") or {},
            "raw_model": payload.get("model", model),
        }

    def extract_text_from_images(
        self,
        image_urls: list[str],
        source_name: str,
        model: str | None = None,
    ) -> str:
        if not image_urls:
            return ""

        payload = self._post_chat_completion(
            {
                "model": model or self.settings.mammouth_vision_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            # OCR is done through the same chat-completions
                            # interface by mixing one text instruction with one
                            # or more image_url parts.
                            {
                                "type": "text",
                                "text": (
                                    "Extrahiere den vollstaendigen lesbaren Text aus diesen Bewerbungsunterlagen. "
                                    "Nutze OCR, wenn noetig. Gib ausschliesslich den erkannten Text in sinnvoller "
                                    f"Lesereihenfolge zurueck. Quelle: {source_name}"
                                ),
                            },
                            *({"type": "image_url", "image_url": {"url": image_url}} for image_url in image_urls),
                        ],
                    }
                ],
                "temperature": 0,
                "max_tokens": 2200,
            }
        )

        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected Mammouth vision response: {payload}") from exc

        text_content = self._extract_text_content(message)
        if not text_content:
            raise RuntimeError(
                f"Kein OCR-Text fuer {source_name} extrahiert. Antwort: {json.dumps(payload, ensure_ascii=False)}"
            )
        return text_content

    def complete_with_images(
        self,
        prompt: str,
        image_urls: list[str],
        model: str | None = None,
        max_tokens: int = 4000,
    ) -> str:
        if not image_urls:
            return ""

        payload = self._post_chat_completion(
            {
                "model": model or self.settings.mammouth_vision_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            *({"type": "image_url", "image_url": {"url": image_url}} for image_url in image_urls),
                        ],
                    }
                ],
                "temperature": 0,
                "max_tokens": max_tokens,
            }
        )

        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected Mammouth vision response: {payload}") from exc
        return self._extract_text_content(message)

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
