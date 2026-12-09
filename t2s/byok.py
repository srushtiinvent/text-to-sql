"""Running a question on a visitor's own provider keys ("bring your own key").

The gateway charges a call to the visitor's provider account when their key for that
provider comes with the request. A candidate whose model belongs to a provider the
visitor has no key for would be served on the site's key instead, so before the run
every such model is moved to a provider the visitor does have a key for.
"""
from __future__ import annotations

import copy
import re

from .config import CandidateSpec, Config

PROVIDERS = ("gemini", "groq", "openrouter")
# Order to fill gaps from: Gemini's free key is the easiest to get and the most generous.
_PREFERENCE = ("gemini", "groq", "openrouter")
_KEY_SHAPE = re.compile(r"^[A-Za-z0-9_\-.:]{10,200}$")


def clean_keys(raw: dict[str, str | None]) -> dict[str, str]:
    """Keep only well-formed keys for providers the gateway knows."""
    out = {}
    for p in PROVIDERS:
        k = (raw.get(p) or "").strip()
        if k and _KEY_SHAPE.match(k):
            out[p] = k
    return out


def model_provider(model: str, byok_models: dict[str, str]) -> str | None:
    for provider, m in byok_models.items():
        if model == m:
            return provider
    m = model.lower()
    if m.startswith("gemini") or m.startswith("google/gemini"):
        return "gemini"
    if m.endswith(":free") or m.startswith("openrouter/"):
        return "openrouter"
    if m.startswith(("openai/gpt-oss", "llama", "meta-llama/", "qwen/", "moonshotai/")):
        return "groq"
    return None


def plan_for_keys(cfg: Config, providers: set[str]) -> Config:
    """A copy of cfg whose every model runs on one of `providers`."""
    have = [p for p in _PREFERENCE if p in providers]
    if not have:
        raise ValueError("no usable provider key")

    def pick(model: str) -> str:
        p = model_provider(model, cfg.byok_models)
        return model if p in providers else cfg.byok_models[have[0]]

    out = copy.copy(cfg)  # shallow: databases and other shared state stay shared
    out.candidates = [CandidateSpec(pick(c.model), c.prompt, c.temperature) for c in cfg.candidates]
    out.judge_model = pick(cfg.judge_model)
    out.clarify_model = pick(cfg.clarify_model)
    return out
