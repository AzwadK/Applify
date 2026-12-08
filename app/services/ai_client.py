import json
import re
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.models import AIProviderConfig
from app.security import decrypt_secret

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini API (Free tier available)",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.5-flash",
    },
    "openai": {
        "label": "OpenAI API",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
    },
    "anthropic": {
        "label": "Anthropic Claude API",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
    },
    "openrouter": {
        "label": "OpenRouter",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
    },
    "ollama": {
        "label": "Ollama (Local)",
        "default_base_url": "http://localhost:11434/v1",
        "default_model": "llama3.2",
    },
    "lmstudio": {
        "label": "LM Studio (Local)",
        "default_base_url": "http://localhost:1234/v1",
        "default_model": "local-model",
    },
    "custom_openai": {
        "label": "Custom OpenAI-Compatible (Tunnel / Groq / vLLM)",
        "default_base_url": "http://localhost:11434/v1",
        "default_model": "llama3.2",
    },
}


class AIProviderError(Exception):
    pass


@dataclass
class AIConfig:
    provider_type: str
    base_url: str | None
    api_key: str
    model_name: str

    def resolved_base_url(self) -> str:
        raw = (self.base_url or "").strip().rstrip("/")
        if raw:
            return raw
        preset = PROVIDER_PRESETS.get(self.provider_type, {})
        return preset.get("default_base_url", "https://api.openai.com/v1").rstrip("/")


def _extract_json_text(raw: str) -> str:
    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()
    if text.startswith("{") or text.startswith("["):
        return text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


async def _raw_complete(
    client: httpx.AsyncClient,
    config: AIConfig,
    system_prompt: str,
    user_prompt: str,
) -> str:
    ptype = config.provider_type
    base = config.resolved_base_url()

    if ptype == "gemini":
        if not config.api_key:
            raise AIProviderError("Gemini API key is required.")
        url = f"{base}/models/{config.model_name}:generateContent"
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
        }
        resp = await client.post(url, params={"key": config.api_key}, json=payload)
        if resp.status_code >= 400:
            raise AIProviderError(f"Gemini error ({resp.status_code}): {resp.text[:240]}")
        body = resp.json()
        try:
            return body["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIProviderError(f"Unexpected Gemini response format: {exc}") from exc

    if ptype == "anthropic":
        if not config.api_key:
            raise AIProviderError("Anthropic API key is required.")
        url = f"{base}/messages"
        headers = {
            "x-api-key": config.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": config.model_name,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise AIProviderError(f"Anthropic error ({resp.status_code}): {resp.text[:240]}")
        body = resp.json()
        parts = [c.get("text", "") for c in body.get("content", []) if c.get("type") == "text"]
        if not parts:
            raise AIProviderError("Empty response from Anthropic.")
        return "\n".join(parts)

    # OpenAI-compatible (openai, openrouter, ollama, lmstudio, custom_openai)
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    if ptype == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/AzwadK/Applify"
        headers["X-Title"] = "Applify"

    payload = {
        "model": config.model_name,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if ptype in {"openai", "openrouter"}:
        payload["response_format"] = {"type": "json_object"}

    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise AIProviderError(f"{ptype} error ({resp.status_code}): {resp.text[:240]}")
    body = resp.json()
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError(f"Unexpected OpenAI-compatible response: {exc}") from exc


async def complete_json(
    config: AIConfig,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 90.0,
) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            raw = await _raw_complete(client, config, system_prompt, user_prompt)
        except httpx.HTTPError as exc:
            raise AIProviderError(f"Network error contacting {config.provider_type}: {exc}") from exc

        cleaned = _extract_json_text(raw)
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # Retry once with explicit JSON repair instruction for smaller/local models
        repair_prompt = (
            "Your previous response was not valid JSON. Return ONLY a single valid JSON object "
            "with no prose or markdown fences.\n\n"
            f"Original request:\n{user_prompt}\n\nPrevious broken output:\n{raw[:1500]}"
        )
        try:
            repaired_raw = await _raw_complete(client, config, system_prompt, repair_prompt)
            repaired_clean = _extract_json_text(repaired_raw)
            parsed = json.loads(repaired_clean)
            if isinstance(parsed, dict):
                return parsed
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise AIProviderError(f"Model returned invalid JSON after retry: {exc}") from exc

    raise AIProviderError("Model response was not a JSON object.")


async def list_models(config: AIConfig, timeout: float = 15.0) -> list[str]:
    ptype = config.provider_type
    base = config.resolved_base_url()
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            if ptype == "gemini":
                if not config.api_key:
                    raise AIProviderError("API key required to list Gemini models.")
                resp = await client.get(f"{base}/models", params={"key": config.api_key})
                resp.raise_for_status()
                models: list[str] = []
                for item in resp.json().get("models", []):
                    methods = item.get("supportedGenerationMethods", [])
                    if "generateContent" in methods:
                        name = str(item.get("name", ""))
                        models.append(name.removeprefix("models/"))
                return sorted(set(models))

            if ptype == "anthropic":
                if not config.api_key:
                    raise AIProviderError("Anthropic API key is required.")
                curated = [
                    "claude-sonnet-4-20250514",
                    "claude-3-7-sonnet-latest",
                    "claude-3-5-haiku-latest",
                ]
                resp = await client.get(
                    f"{base}/models",
                    headers={"x-api-key": config.api_key, "anthropic-version": "2023-06-01"},
                )
                if resp.status_code == 200:
                    data = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
                    return data or curated
                if resp.status_code == 404:
                    return curated
                raise AIProviderError(f"Anthropic auth/API error ({resp.status_code}): {resp.text[:180]}")

            headers = {}
            if config.api_key:
                headers["Authorization"] = f"Bearer {config.api_key}"
            resp = await client.get(f"{base}/models", headers=headers)
            resp.raise_for_status()
            payload = resp.json()
            items = payload.get("data", []) if isinstance(payload, dict) else []
            return [str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")]
        except httpx.HTTPError as exc:
            raise AIProviderError(f"Could not list models from {ptype}: {exc}") from exc


async def test_connection(config: AIConfig) -> tuple[bool, str]:
    try:
        models = await list_models(config, timeout=10.0)
        if models:
            return True, f"Connected! Found {len(models)} model(s) (e.g. {', '.join(models[:3])})."
        # Some custom OpenAI endpoints omit /models; try minimal JSON ping
        await complete_json(config, "Reply with JSON.", 'Return {"ok": true}', timeout=15.0)
        return True, f"Connected to {config.model_name}!"
    except AIProviderError as exc:
        return False, str(exc)


test_connection.__test__ = False  # type: ignore[attr-defined]


def get_active_ai_config(
    session: Session,
    secret_key: str,
    provider_id: int | None = None,
) -> tuple[AIProviderConfig, AIConfig]:
    row = None
    if provider_id is not None:
        row = session.query(AIProviderConfig).filter_by(id=provider_id, is_enabled=True).first()
    if row is None:
        row = (
            session.query(AIProviderConfig)
            .filter_by(is_enabled=True, is_default=True)
            .first()
        )
    if row is None:
        row = session.query(AIProviderConfig).filter_by(is_enabled=True).first()
    if row is None:
        raise AIProviderError("No AI provider is configured yet. Add one in Connections & Settings.")
    api_key = decrypt_secret(row.encrypted_api_key or "", secret_key)
    return row, AIConfig(
        provider_type=row.provider_type,
        base_url=row.base_url,
        api_key=api_key,
        model_name=row.model_name,
    )
