"""Chat APIs: Anthropic (Claude), OpenAI and OpenAI-compatible services.

Standard library only (urllib). Requests are built and parsed by plain
functions so they can be tested without the network. ``stream_chat`` yields
text pieces as the answer arrives (server-sent events).
"""
from __future__ import annotations

import json
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field

TIMEOUT = 120


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    base_url: str
    models: tuple[str, ...]
    key_url: str = ""
    needs_key: bool = True
    kind: str = "openai"          # wire format: 'anthropic' or 'openai'


PROVIDERS = {
    "anthropic": Provider(
        "anthropic", "Claude (Anthropic)", "https://api.anthropic.com/v1",
        ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"),
        "https://console.anthropic.com/settings/keys", kind="anthropic"),
    "openai": Provider(
        "openai", "OpenAI (ChatGPT)", "https://api.openai.com/v1",
        ("gpt-6.2-sol", "gpt-6.2-astra"),
        "https://platform.openai.com/api-keys"),
    "compatible": Provider(
        "compatible", "Совместимый с OpenAI (DeepSeek, OpenRouter, Ollama…)", "https://openrouter.ai/api/v1",
        (), "", needs_key=False),
}

COMPATIBLE_PRESETS = {
    "OpenRouter": "https://openrouter.ai/api/v1",
    "DeepSeek": "https://api.deepseek.com/v1",
    "Ollama (на этом компьютере)": "http://localhost:11434/v1",
    "LM Studio (на этом компьютере)": "http://localhost:1234/v1",
}


class ChatError(RuntimeError):
    """A message for the user (already in Russian)."""


@dataclass
class ChatRequest:
    provider: Provider
    model: str
    system: str
    messages: list[dict] = field(default_factory=list)   # [{'role': 'user'|'assistant', 'content': str}]
    api_key: str = ""
    base_url: str = ""
    max_tokens: int = 4096
    temperature: float | None = 0.3


def build_http_request(req: ChatRequest, *, stream: bool) -> urllib.request.Request:
    base = (req.base_url or req.provider.base_url).rstrip("/")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream" if stream else "application/json",
               "User-Agent": "PzKpfw-ai-assistant"}
    if req.provider.kind == "anthropic":
        url = base + "/messages"
        headers["x-api-key"] = req.api_key
        headers["anthropic-version"] = "2023-06-01"
        body = {"model": req.model, "max_tokens": req.max_tokens, "system": req.system,
                "messages": [{"role": m["role"], "content": m["content"]} for m in req.messages]}
        if req.temperature is not None:
            body["temperature"] = req.temperature
    else:
        url = base + "/chat/completions"
        if req.api_key:
            headers["Authorization"] = "Bearer " + req.api_key
        body = {"model": req.model,
                "messages": [{"role": "system", "content": req.system}] +
                            [{"role": m["role"], "content": m["content"]} for m in req.messages]}
        if req.provider.key == "openai":
            body["max_completion_tokens"] = req.max_tokens
        else:
            body["max_tokens"] = req.max_tokens
    if stream:
        body["stream"] = True
    return urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")


def build_models_request(provider: Provider, api_key: str, base_url: str = "") -> urllib.request.Request:
    base = (base_url or provider.base_url).rstrip("/")
    headers = {"User-Agent": "PzKpfw-ai-assistant"}
    if provider.kind == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif api_key:
        headers["Authorization"] = "Bearer " + api_key
    return urllib.request.Request(base + "/models", headers=headers)


def parse_models(payload: dict) -> list[str]:
    items = payload.get("data") or payload.get("models") or []
    names = []
    for item in items:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name")
            if isinstance(name, str):
                names.append(name)
    return sorted(set(names))


def parse_reply(provider: Provider, payload: dict) -> str:
    if provider.kind == "anthropic":
        return "".join(part.get("text", "") for part in payload.get("content", []) if part.get("type") == "text")
    choices = payload.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content or ""


def parse_stream_event(provider: Provider, data: str) -> str | None:
    """Text of one server-sent event (the part after 'data: '); None at the end."""
    data = data.strip()
    if not data:
        return ""
    if data == "[DONE]":
        return None
    try:
        event = json.loads(data)
    except ValueError:
        return ""
    if provider.kind == "anthropic":
        kind = event.get("type")
        if kind == "content_block_delta":
            delta = event.get("delta") or {}
            return delta.get("text", "") if delta.get("type") in (None, "text_delta") else ""
        if kind == "message_stop":
            return None
        if kind == "error":
            raise ChatError(_error_text(event.get("error") or {}))
        return ""
    if "error" in event:
        raise ChatError(_error_text(event["error"]))
    choices = event.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    return delta.get("content") or ""


def _error_text(error) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error.get("type") or error)
    return str(error)


def explain_http_error(status: int, body: str, provider: Provider) -> str:
    detail = ""
    try:
        payload = json.loads(body)
        detail = _error_text(payload.get("error", payload))
    except ValueError:
        detail = body.strip()[:300]
    if status == 401:
        return "Ключ API не принят (401). Проверьте ключ в настройках помощника."
    if status == 403:
        return "Доступ запрещён (403): у ключа нет прав на эту модель или сервис недоступен из вашей страны." + (f"\n{detail}" if detail else "")
    if status == 404:
        return f"Модель или адрес не найдены (404). Проверьте имя модели.\n{detail}"
    if status == 429:
        return "Слишком много запросов или закончился баланс (429). Подождите или пополните счёт." + (f"\n{detail}" if detail else "")
    if status >= 500:
        return f"Сервис {provider.label} временно недоступен ({status}). Попробуйте позже."
    return f"Ошибка {status}: {detail}"


def _open(request, timeout=TIMEOUT):
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace") if exc.fp else ""
        raise ChatError(explain_http_error(exc.code, body, _provider_of(request))) from None
    except (urllib.error.URLError, socket.timeout, ssl.SSLError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ChatError(f"Нет связи с сервисом: {reason}. Проверьте интернет, прокси или адрес сервиса.") from None


def _provider_of(request):
    url = request.full_url
    for provider in PROVIDERS.values():
        if url.startswith(provider.base_url):
            return provider
    return PROVIDERS["compatible"]


def list_models(provider: Provider, api_key: str, base_url: str = "") -> list[str]:
    with _open(build_models_request(provider, api_key, base_url), timeout=30) as response:
        return parse_models(json.loads(response.read().decode("utf-8")))


def chat(req: ChatRequest) -> str:
    with _open(build_http_request(req, stream=False)) as response:
        return parse_reply(req.provider, json.loads(response.read().decode("utf-8")))


def stream_chat(req: ChatRequest, cancelled=lambda: False):
    """Yield pieces of the answer. Stops early when cancelled() is true."""
    response = _open(build_http_request(req, stream=True))
    try:
        content_type = response.headers.get("Content-Type", "")
        if "event-stream" not in content_type:
            # Some compatible servers ignore stream=true: one JSON answer.
            yield parse_reply(req.provider, json.loads(response.read().decode("utf-8")))
            return
        for raw in response:
            if cancelled():
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line.startswith("data:"):
                continue
            piece = parse_stream_event(req.provider, line[5:])
            if piece is None:
                return
            if piece:
                yield piece
    finally:
        response.close()
