import httpx
import pytest
import respx

from app.services.ai_client import AIConfig, AIProviderError, complete_json, list_models, test_connection


@respx.mock
async def test_gemini_complete_json_parses_response():
    respx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '{"score": 91, "note": "Strong match"}'}]}}
                ]
            },
        )
    )
    cfg = AIConfig(provider_type="gemini", base_url=None, api_key="AIza-test", model_name="gemini-2.5-flash")
    data = await complete_json(cfg, "Return JSON.", "Evaluate CV")
    assert data == {"score": 91, "note": "Strong match"}


@respx.mock
async def test_anthropic_complete_json_parses_response():
    respx.post("https://api.anthropic.com/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": '{"summary": "Tailored summary"}'}]},
        )
    )
    cfg = AIConfig(provider_type="anthropic", base_url=None, api_key="sk-ant-test", model_name="claude-sonnet-4-20250514")
    data = await complete_json(cfg, "Return JSON.", "Tailor")
    assert data["summary"] == "Tailored summary"


@respx.mock
async def test_ollama_strips_markdown_fences_and_retries_malformed_json():
    route = respx.post("http://localhost:11434/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(200, json={"choices": [{"message": {"content": "Not valid json {{"}}]}),
            httpx.Response(
                200,
                json={"choices": [{"message": {"content": '```json\n{"ok": true, "model": "llama3"}\n```'}}]},
            ),
        ]
    )
    cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    data = await complete_json(cfg, "Return JSON.", "Do work")
    assert data == {"ok": True, "model": "llama3"}
    assert route.call_count == 2


@respx.mock
async def test_malformed_json_after_retry_raises_clean_error():
    respx.post("http://localhost:11434/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "still broken"}}]})
    )
    cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    with pytest.raises(AIProviderError):
        await complete_json(cfg, "Return JSON.", "Do work")


@respx.mock
async def test_list_models_and_test_connection_for_ollama_and_gemini():
    respx.get("http://localhost:11434/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "llama3.2"}, {"id": "qwen2.5:14b"}]})
    )
    respx.get("https://generativelanguage.googleapis.com/v1beta/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
                ]
            },
        )
    )
    ollama_cfg = AIConfig(provider_type="ollama", base_url="http://localhost:11434/v1", api_key="", model_name="llama3.2")
    models = await list_models(ollama_cfg)
    assert "llama3.2" in models and "qwen2.5:14b" in models
    ok, msg = await test_connection(ollama_cfg)
    assert ok is True

    gem_cfg = AIConfig(provider_type="gemini", base_url=None, api_key="AIza-test", model_name="gemini-2.5-flash")
    gem_models = await list_models(gem_cfg)
    assert gem_models == ["gemini-2.5-flash"]
