"""Visitors' own provider keys: the right models, the right headers, nothing on the site's quota."""
import asyncio
import json

import httpx
import pytest

from t2s.byok import clean_keys, model_provider, plan_for_keys
from t2s.config import CandidateSpec, Config
from t2s.llm import GatewayError, GatewayLLM

MODELS = {"gemini": "gemini-3.1-flash-lite", "groq": "openai/gpt-oss-20b",
          "openrouter": "nvidia/nemotron-3-ultra-550b-a55b:free"}


def _cfg():
    c = Config()
    c.byok_models = dict(MODELS)
    c.candidates = [CandidateSpec(MODELS["gemini"]), CandidateSpec(MODELS["groq"], "plan"),
                    CandidateSpec(MODELS["openrouter"], "decompose")]
    c.judge_model = MODELS["groq"]
    c.clarify_model = "auto"
    return c


def test_clean_keys_drops_junk():
    assert clean_keys({"gemini": "  AIzaSyAbc123456789  ", "groq": "x", "other": "AIzaSyAbc123456789"}) \
        == {"gemini": "AIzaSyAbc123456789"}
    assert clean_keys({"gemini": "has spaces in it oops"}) == {}


def test_model_provider():
    assert model_provider("gemini-2.5-flash", MODELS) == "gemini"
    assert model_provider("meta-llama/llama-3.3:free", MODELS) == "openrouter"
    assert model_provider("auto", MODELS) is None


def test_gemini_only_moves_everything_to_gemini():
    cfg = _cfg()
    plan = plan_for_keys(cfg, {"gemini"})
    assert {c.model for c in plan.candidates} == {MODELS["gemini"]}
    assert [c.prompt for c in plan.candidates] == ["direct", "plan", "decompose"]  # diversity kept
    assert plan.judge_model == plan.clarify_model == MODELS["gemini"]
    assert cfg.candidates[1].model == MODELS["groq"]       # the site's config is untouched
    assert plan.databases is cfg.databases                  # uploads stay visible


def test_partial_keys_keep_matching_models():
    plan = plan_for_keys(_cfg(), {"gemini", "groq"})
    assert [c.model for c in plan.candidates] == [MODELS["gemini"], MODELS["groq"], MODELS["gemini"]]
    assert plan.judge_model == MODELS["groq"]


def test_no_keys_is_an_error():
    with pytest.raises(ValueError):
        plan_for_keys(_cfg(), set())


def _gateway(handler):
    llm = GatewayLLM("http://gw", "site-key", max_retries=3, requests_per_minute=1)
    llm._client = httpx.AsyncClient(base_url="http://gw", transport=httpx.MockTransport(handler),
                                    headers={"Authorization": "Bearer site-key"})
    return llm


def test_visitor_keys_are_sent_as_headers_and_skip_site_pacing():
    seen = []

    def handler(req):
        seen.append(dict(req.headers))
        return httpx.Response(200, json={"choices": [{"message": {"content": "SELECT 1"}}], "model": "m"})

    async def go():
        llm = _gateway(handler)
        keyed = llm.with_provider_keys({"gemini": "AIzaSyAbc123456789"})
        for _ in range(3):  # site pacing is 1/min: this would hang if it applied
            await asyncio.wait_for(keyed.chat([{"role": "user", "content": "q"}], "m"), 2)
    asyncio.run(go())
    assert all(h["x-provider-key-gemini"] == "AIzaSyAbc123456789" for h in seen)


def test_final_gateway_errors_are_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(429, json={"error": {"code": "own_keys_required", "message": "add your key"}})

    async def go():
        await _gateway(handler).chat([{"role": "user", "content": "q"}], "m")
    with pytest.raises(GatewayError) as e:
        asyncio.run(go())
    assert len(calls) == 1 and e.value.code == "own_keys_required" and "own_keys_required" in str(e.value)


def test_check_provider_keys():
    def handler(req):
        assert req.url.path == "/v1/byok/check" and req.headers["x-provider-key-groq"] == "gsk_abcdefghijkl"
        return httpx.Response(200, json={"results": {"groq": {"ok": True}}})

    out = asyncio.run(_gateway(handler).check_provider_keys({"groq": "gsk_abcdefghijkl"}))
    assert json.dumps(out) == '{"groq": {"ok": true}}'
