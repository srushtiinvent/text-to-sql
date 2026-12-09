"""LLM client that talks to the LLM Gateway (OpenAI-compatible) plus a fake for tests.

All model traffic goes through the gateway, so caching, provider fallback and
cost logging happen there. This client only adds usage accounting and retries
for transport-level failures.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol


@dataclass
class LLMResponse:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    by_tag: dict[str, int] = field(default_factory=dict)

    def add(self, r: LLMResponse, tag: str) -> None:
        self.calls += 1
        self.prompt_tokens += r.prompt_tokens
        self.completion_tokens += r.completion_tokens
        self.latency_ms += r.latency_ms
        self.by_tag[tag] = self.by_tag.get(tag, 0) + 1

    def to_dict(self) -> dict:
        return dict(calls=self.calls, prompt_tokens=self.prompt_tokens,
                    completion_tokens=self.completion_tokens,
                    latency_ms=round(self.latency_ms, 1), by_tag=dict(self.by_tag))


class LLM(Protocol):
    async def chat(self, messages: list[dict], model: str, temperature: float = 0.0,
                   max_tokens: int = 1024, tag: str = "") -> LLMResponse: ...

    async def embed(self, texts: list[str], model: str) -> list[list[float]]: ...


class GatewayError(RuntimeError):
    """The gateway answered with an error. `code` is its machine-readable reason, if any
    (e.g. own_keys_required, free_flights_used, no_provider_available)."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"gateway {status} {code or ''}: {message}".replace("  ", " "))
        self.status, self.code, self.message = status, code, message


# Header names the gateway reads a visitor's own provider keys from (see its Keys page).
PROVIDER_KEY_HEADERS = {
    "gemini": "X-Provider-Key-Gemini",
    "groq": "X-Provider-Key-Groq",
    "openrouter": "X-Provider-Key-Openrouter",
}


def provider_key_headers(keys: dict[str, str]) -> dict[str, str]:
    return {PROVIDER_KEY_HEADERS[p]: k for p, k in keys.items() if p in PROVIDER_KEY_HEADERS and k}


class GatewayLLM:
    """OpenAI-format client for the LLM Gateway."""

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 60.0, max_retries: int = 2,
                 requests_per_minute: int = 0):
        import httpx  # imported lazily so the core package works without it in tests

        # Client-side pacing: stay under the gateway key's per-minute limit instead of
        # bursting into 429s. 0 disables it.
        self.rpm = requests_per_minute
        self._sent: list[float] = []
        self._pace_lock = asyncio.Lock()

        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=timeout_s,
        )
        self._httpx = httpx
        self.max_retries = max_retries

    def with_provider_keys(self, keys: dict[str, str]) -> "KeyedGateway":
        """A view of this client that sends a visitor's own provider keys with every call."""
        return KeyedGateway(self, provider_key_headers(keys))

    async def check_provider_keys(self, keys: dict[str, str]) -> dict:
        """Ask the gateway whether each key works (POST /v1/byok/check). Never stores them."""
        resp = await self._client.post("/v1/byok/check", headers=provider_key_headers(keys),
                                       timeout=30)
        if resp.status_code >= 400:
            raise _gateway_error(resp)
        return (resp.json() or {}).get("results") or {}

    async def chat(self, messages, model, temperature=0.0, max_tokens=1024, tag="",
                   _headers: dict | None = None):
        body = {"model": model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens}
        data = await self._post("/v1/chat/completions", body, _headers)
        usage = data.get("usage") or {}
        return LLMResponse(
            text=data["choices"][0]["message"].get("content") or "",
            model=data.get("model", model),
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            latency_ms=data.pop("_latency_ms", 0.0),
        )

    async def embed(self, texts, model):
        data = await self._post("/v1/embeddings", {"model": model, "input": texts})
        return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]

    async def _pace(self) -> None:
        if self.rpm <= 0:
            return
        async with self._pace_lock:  # sliding 60 s window shared by all concurrent calls
            while True:
                now = time.monotonic()
                self._sent = [t for t in self._sent if now - t < 60]
                if len(self._sent) < self.rpm:
                    self._sent.append(now)
                    return
                await asyncio.sleep(60 - (now - self._sent[0]) + 0.05)

    async def _post(self, path: str, body: dict, headers: dict | None = None) -> dict:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            if not headers:  # pacing protects the site's quota; visitor keys spend their own
                await self._pace()
            start = time.perf_counter()
            try:
                resp = await self._client.post(path, json=body, headers=headers)
                if resp.status_code in (429, 502, 503, 504) and attempt < self.max_retries \
                        and _error_code(resp) not in _FINAL_CODES:
                    retry_after = float(resp.headers.get("retry-after", 2 ** attempt))
                    await asyncio.sleep(min(retry_after, 30))
                    continue
                if resp.status_code >= 400:
                    raise _gateway_error(resp)
                data = resp.json()
                data["_latency_ms"] = (time.perf_counter() - start) * 1000
                return data
            except (self._httpx.TransportError, self._httpx.TimeoutException) as e:
                last_exc = e
                await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"gateway request failed after retries: {last_exc}")

    async def aclose(self) -> None:
        await self._client.aclose()


# Errors that waiting will not fix today, so retrying only burns time.
_FINAL_CODES = {"own_keys_required", "free_flights_used", "signup_limit", "quota_exhausted"}


def _error_code(resp) -> str:
    try:
        err = (resp.json() or {}).get("error") or {}
        return str(err.get("code") or "") if isinstance(err, dict) else ""
    except Exception:
        return ""


def _gateway_error(resp) -> GatewayError:
    message = resp.reason_phrase or "error"
    try:
        err = (resp.json() or {}).get("error")
        if isinstance(err, dict):
            message = str(err.get("message") or message)
        elif err:
            message = str(err)
    except Exception:
        pass
    return GatewayError(resp.status_code, _error_code(resp), message[:300])


class KeyedGateway:
    """Sends a visitor's own provider keys with each call; shares the main client's connection."""

    def __init__(self, inner: GatewayLLM, headers: dict[str, str]):
        self.inner, self.headers = inner, headers

    async def chat(self, messages, model, temperature=0.0, max_tokens=1024, tag=""):
        return await self.inner.chat(messages, model, temperature, max_tokens, tag,
                                     _headers=self.headers)

    async def embed(self, texts, model):
        return await self.inner.embed(texts, model)


Responder = Callable[[list[dict], str, float, str], str]


class FakeLLM:
    """Deterministic LLM for tests: a function maps (messages, model, temperature, tag) -> text."""

    def __init__(self, responder: Responder):
        self.responder = responder
        self.calls: list[dict] = []

    async def chat(self, messages, model, temperature=0.0, max_tokens=1024, tag=""):
        self.calls.append({"messages": messages, "model": model,
                           "temperature": temperature, "tag": tag})
        text = self.responder(messages, model, temperature, tag)
        return LLMResponse(text=text, model=model, prompt_tokens=len(str(messages)) // 4,
                           completion_tokens=len(text) // 4)

    async def embed(self, texts, model):
        raise NotImplementedError


class TrackedLLM:
    """Wraps any LLM and records usage per pipeline run."""

    def __init__(self, inner: LLM):
        self.inner = inner
        self.usage = Usage()

    async def chat(self, messages, model, temperature=0.0, max_tokens=1024, tag=""):
        r = await self.inner.chat(messages, model, temperature, max_tokens, tag)
        self.usage.add(r, tag)
        return r

    async def embed(self, texts, model):
        return await self.inner.embed(texts, model)


# ------------------------------------------------------------------ parsing

_FENCE = re.compile(r"```(?:sql|sqlite|postgresql|postgres)?\s*\n(.*?)```", re.S | re.I)
_SQL_START = re.compile(r"\b(WITH|SELECT)\b", re.I)


def extract_sql(text: str) -> str:
    """Pull the SQL out of a model response (last fenced block wins; else from the first SELECT/WITH)."""
    blocks = _FENCE.findall(text)
    if blocks:
        sql = blocks[-1]
    else:
        m = _SQL_START.search(text)
        sql = text[m.start():] if m else text
    sql = sql.strip()
    while sql.endswith(";"):
        sql = sql[:-1].rstrip()
    return sql


def extract_json(text: str) -> dict:
    """Parse the first JSON object in a model response; tolerate code fences and chatter."""
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return {}
