"""Configuration loaded from a TOML file (stdlib tomllib, no extra dependency).

Every component reads its settings from here, so ablations are just config overrides.
"""
from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class CandidateSpec:
    model: str
    prompt: str = "direct"  # direct | plan | decompose
    temperature: float = 0.0


@dataclass
class DatabaseSpec:
    name: str
    dialect: str  # sqlite | postgres
    path: str | None = None  # sqlite file
    dsn_env: str | None = None  # env var holding a Postgres DSN (read-only user)
    description_dir: str | None = None  # BIRD-style database_description/ folder


@dataclass
class Config:
    # gateway
    gateway_url: str = "http://localhost:8080"
    gateway_key_env: str = "GATEWAY_KEY"
    gateway_timeout_s: float = 60.0
    gateway_max_retries: int = 4
    gateway_requests_per_minute: int = 0  # client-side pacing; 0 = off

    # models
    judge_model: str = "auto"
    clarify_model: str = "auto"
    embedding_model: str = ""

    # generation
    candidates: list[CandidateSpec] = field(default_factory=lambda: [CandidateSpec("auto")])
    max_repairs: int = 2
    repair_empty_result: bool = False
    max_tokens: int = 1024

    # retrieval
    full_schema_column_threshold: int = 60
    top_k_tables: int = 6
    max_columns_per_table: int = 40
    value_index_max_values_per_column: int = 5000
    value_index_max_value_length: int = 80
    value_match_threshold: float = 0.75
    use_embeddings: bool = False

    # execution
    timeout_s: float = 10.0
    row_limit: int = 10000
    preview_rows: int = 20

    # verification
    distinguish: bool = True
    judge: bool = True
    judge_verify_single: bool = True
    # The judge may change the answer only when the top two result clusters are within
    # this many votes. 0 = ties only; -1 = always (the judge can overrule any majority).
    judge_override_margin: int = 1
    # How many result clusters the judge chooses between (2 = the old top-two behaviour).
    judge_max_options: int = 4
    # Ask the judge a second time with the options reversed; drop the verdict if it flips.
    judge_check_order_bias: bool = False
    sample_sizes: list[int] = field(default_factory=lambda: [8, 32, 128, 512, 2048])
    ddmin_budget: int = 250
    distinguish_seed: int = 7

    # confidence
    confidence_threshold: float = 0.5
    confidence_weights_path: str = "data/confidence_weights.json"

    # eval
    eval_concurrency: int = 4

    # api
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])
    rate_limit_per_minute: int = 10
    # Live questions each visitor may ask per day on the site's gateway key (0 = no daily cap).
    # After that they are shown how to add their own free provider key.
    free_questions_per_day: int = 0
    # Per-minute limit for visitors who brought their own provider key.
    own_key_rate_limit_per_minute: int = 6

    # visitor uploads (CSV / Excel / SQLite), each a private temporary database
    upload_max_mb: float = 10.0
    upload_ttl_minutes: int = 60
    upload_max_tables: int = 10
    upload_max_rows_per_table: int = 200_000
    upload_max_active: int = 100
    upload_per_ip_per_hour: int = 10

    # Model to use for each provider when a visitor brings their own key. Candidates whose
    # provider the visitor has no key for are moved to one they do, so their questions
    # never fall back to the site's quota.
    byok_models: dict[str, str] = field(default_factory=lambda: {
        "gemini": "gemini-3.1-flash-lite",
        "groq": "openai/gpt-oss-20b",
        "openrouter": "nvidia/nemotron-3-ultra-550b-a55b:free",
    })

    databases: dict[str, DatabaseSpec] = field(default_factory=dict)
    base_dir: Path = field(default_factory=Path.cwd)

    @property
    def gateway_key(self) -> str:
        return os.environ.get(self.gateway_key_env, "")

    def resolve(self, p: str | None) -> Path | None:
        if p is None:
            return None
        path = Path(p)
        return path if path.is_absolute() else (self.base_dir / path)

    def with_overrides(self, **overrides: Any) -> "Config":
        new = copy.deepcopy(self)
        for k, v in overrides.items():
            if not hasattr(new, k):
                raise KeyError(f"unknown config key: {k}")
            if k == "candidates":  # accept JSON from the command line
                v = [c if isinstance(c, CandidateSpec) else CandidateSpec(**c) for c in v]
            setattr(new, k, v)
        return new


_SECTION_KEYS = {
    "gateway": {"url": "gateway_url", "api_key_env": "gateway_key_env",
                "timeout_s": "gateway_timeout_s", "max_retries": "gateway_max_retries",
                "requests_per_minute": "gateway_requests_per_minute"},
    "models": {"judge": "judge_model", "clarify": "clarify_model", "embeddings": "embedding_model"},
    "generation": {"max_repairs": "max_repairs", "repair_empty_result": "repair_empty_result",
                   "max_tokens": "max_tokens"},
    "retrieval": {"full_schema_column_threshold": "full_schema_column_threshold",
                  "top_k_tables": "top_k_tables", "max_columns_per_table": "max_columns_per_table",
                  "value_index_max_values_per_column": "value_index_max_values_per_column",
                  "value_index_max_value_length": "value_index_max_value_length",
                  "value_match_threshold": "value_match_threshold",
                  "use_embeddings": "use_embeddings"},
    "execution": {"timeout_s": "timeout_s", "row_limit": "row_limit", "preview_rows": "preview_rows"},
    "verify": {"distinguish": "distinguish", "judge": "judge",
               "judge_verify_single": "judge_verify_single",
               "judge_override_margin": "judge_override_margin",
               "judge_max_options": "judge_max_options",
               "check_order_bias": "judge_check_order_bias", "sample_sizes": "sample_sizes",
               "ddmin_budget": "ddmin_budget", "seed": "distinguish_seed"},
    "confidence": {"threshold": "confidence_threshold", "weights_path": "confidence_weights_path"},
    "eval": {"concurrency": "eval_concurrency"},
    "api": {"cors_origins": "cors_origins", "rate_limit_per_minute": "rate_limit_per_minute",
            "free_questions_per_day": "free_questions_per_day",
            "own_key_rate_limit_per_minute": "own_key_rate_limit_per_minute"},
    "uploads": {"max_mb": "upload_max_mb", "ttl_minutes": "upload_ttl_minutes",
                "max_tables": "upload_max_tables", "max_rows_per_table": "upload_max_rows_per_table",
                "max_active": "upload_max_active", "per_ip_per_hour": "upload_per_ip_per_hour"},
}


def load_config(path: str | Path) -> Config:
    path = Path(path)
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    cfg = Config(base_dir=path.resolve().parent)
    for section, mapping in _SECTION_KEYS.items():
        for key, attr in mapping.items():
            if key in raw.get(section, {}):
                setattr(cfg, attr, raw[section][key])
    if raw.get("byok", {}).get("models"):
        cfg.byok_models = {**cfg.byok_models, **raw["byok"]["models"]}
    cands = raw.get("generation", {}).get("candidates")
    if cands:
        cfg.candidates = [CandidateSpec(**c) for c in cands]
    for name, spec in raw.get("databases", {}).items():
        cfg.databases[name] = DatabaseSpec(name=name, **spec)
    return cfg
