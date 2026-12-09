# Verified Text-to-SQL

[![tests](https://github.com/srushtiinvent/text-to-sql/actions/workflows/ci.yml/badge.svg)](https://github.com/srushtiinvent/text-to-sql/actions/workflows/ci.yml)
<!-- LIVE-DEMO: replace this comment with:  **Live demo:** https://<your-service>.onrender.com (first load can take ~1 minute while the free server wakes up) -->

![A question going through the pipeline: 5 candidate queries, grouped by their results, a tiny example that tells the groups apart, the judge's decision, and the final answer with confidence](docs/img/demo.gif)

Ask a database a question in plain English. Instead of trusting one LLM's SQL, this system **writes several candidate queries, runs them, and checks them against each other**. When they disagree, it builds a *tiny example database* that shows exactly where they differ and asks a judge to decide. When it still isn't sure, it **abstains and asks a clarifying question** instead of guessing.

```
Q: Which customers spent more than 10,000 last month?

  5 candidates → 2 result clusters (3 vs 2)
  distinguishing example: 1 customer + 1 cancelled order (found among 1,500 orders)
     query A → []            (ignores cancelled orders)
     query B → ["Zoya Iyer"] (counts the cancelled order)
  judge: A — "B counts a cancelled order as spending"
  confidence 0.91 → answer: 23 customers
```

## Results

Preliminary run on a 50-question, difficulty-stratified sample of BIRD dev (`runs/dev50`). With n=50, each number is uncertain by roughly ±7 points.

| Method (BIRD dev, n=50) | Execution accuracy |
|---|---|
| First candidate only | 58.0% |
| Majority vote over result clusters | 60.0% |
| **Verified pipeline** | **60.0%** |
| Oracle (any candidate correct) | 74.0% |

By difficulty, the verified pipeline scores 70% on simple questions (n=30), 47% on moderate (n=15) and 40% on challenging (n=5).

On this run the judge did not yet beat majority vote: it picked correctly in 42% of 26 disagreements, and 6 questions were lost because it chose the wrong cluster when a right one existed. The gap between the pipeline (60%) and the oracle (74%) is the headroom better selection can recover.

**Follow-up experiment: letting the judge choose among up to 4 groups instead of the top 2** (`runs/dev50_multi`, same 50 questions). Accuracy stayed at 60%, with exactly the same 30 questions right; no question was gained or lost. The candidates found a correct query less often this time (oracle 66% vs 74%, on 4 simple questions), so the run doesn't show whether wider choice helps. It did surface a more useful signal: when picking between disagreeing groups, the judge was right 35% of the time with the distinguishing example and 67% without it (n=17 vs 3). That is too few to conclude from, but it makes the judge prompt the next thing to test.

At confidence threshold 0.5 the system answered 98% of questions, with 61.2% accuracy on those. The confidence weights are not yet calibrated on a held-out split (`eval/calibrate.py`), so treat this as in-sample.

Ablations (accuracy with each component removed) have not been run yet: `python -m eval.ablate --dataset bird/dev.json --db-root bird/dev_databases --limit 200`.

## Design decisions

The short version. The full reasoning, including what was rejected, is in [`docs/design.md`](docs/design.md).

- **Several candidates instead of one model's answer.** On the BIRD sample, the first query was right 58% of the time, but at least one of the 5 candidates was right 74% of the time. Generating several and choosing well is where the accuracy is.
- **Group by results, not by SQL text.** Two queries that look different but return the same rows agree. Two that look alike but return different rows don't. Row order, column order and int/float differences are ignored.
- **Show the judge a tiny example, not just two queries.** When groups disagree, the system shrinks the real tables (delta debugging) to the few rows where they give different answers, for example one customer with one cancelled order. Reading "this query counts a cancelled order" is much easier for a model than comparing two 15-line queries.
- **The judge can overrule the majority.** The biggest group isn't always right: three models can make the same mistake.
- **Abstain when unsure.** Below a confidence threshold, it asks a clarifying question instead of guessing.
- **Safety comes from the database, not from parsing SQL.** SQLite is opened read-only with an authorizer that only permits reads, `trusted_schema` off, a deadline and a row limit. Postgres uses a SELECT-only role in a read-only transaction. The SQL parser only produces friendlier error messages.
- **No vector database.** A schema has at most a few thousand columns, so BM25 plus a numpy matrix is microseconds and has no extra infrastructure.
- **Visitor data stays short-lived.** Uploads get an unguessable id, are never listed, are kept out of URLs and access logs, and are deleted after 60 minutes or on restart. Visitors' own API keys stay in their browser and are only forwarded per request.

**Known limitations**

- n=50 is small: each accuracy number is uncertain by about ±7 points.
- Confidence weights aren't yet calibrated on a held-out split.
- On the free hosting plan, the daily free-question count and uploads are kept in memory, so they reset when the server sleeps.
- Postgres support is tested on the demo database only; BIRD is SQLite.

## How it works

```mermaid
flowchart LR
  Q[Question] --> R[Schema retrieval<br/>BM25 + value index + FK join paths]
  R --> G[5 candidates<br/>different prompts / temps / models]
  G -->|execution error| G
  G --> X[Safe execution<br/>read-only, timeout, row limit]
  X --> C[Cluster by result rows]
  C -->|all agree| V[Judge verifies]
  C -->|disagree| D[Distinguishing example<br/>sample + ddmin to ~3 rows]
  D --> J[Judge picks]
  V --> S[Confidence score]
  J --> S
  S -->|high| A[Answer]
  S -->|low| K[Clarifying question]
```

| Stage | What it does | Code |
|---|---|---|
| Retrieval | For large schemas: BM25 over column docs, fuzzy value index (finds which column contains "Pune"), Steiner-tree join completion over foreign keys. Small schemas go into the prompt whole. | `t2s/retrieval/` |
| Generation | N candidates in parallel via the LLM Gateway; each repairs itself on execution errors | `t2s/generate/` |
| Execution | SQLite: read-only file + authorizer callback + deadline. Postgres: SELECT-only role + read-only transaction + statement timeout. A sqlglot tree walk gives friendly errors, but is not the safety boundary. | `t2s/execute/` |
| Clustering | Group by result multiset (row order, column order and int/float differences ignored) | `t2s/verify/cluster.py` |
| Distinguishing example | Sample rows + FK parents into in-memory SQLite until the two queries differ, then shrink with delta debugging | `t2s/verify/distinguish.py` |
| Judge | Picks between the top two clusters using the example, or verifies a unanimous answer | `t2s/verify/judge.py` |
| Confidence | Logistic score over agreement, margin, judge verdict…; weights learned on a held-out split | `t2s/confidence.py`, `eval/calibrate.py` |

Why each decision was made, and what was rejected: [`docs/design.md`](docs/design.md).

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/make_demo_db.py          # demo shop database (SQLite + Postgres dump)
cp config.example.toml config.toml      # set model names your gateway exposes
cp .env.example .env && set -a && source .env && set +a   # GATEWAY_KEY=gw_...
pytest -q                               # offline tests, no LLM needed
uvicorn api.main:app --reload --port 8000
```

```bash
curl -s localhost:8000/api/ask -H 'content-type: application/json' \
  -d '{"database":"shop","question":"Which customers spent more than 10,000 last month?","evidence":"last month refers to October 2026"}' | jq '.answer, .confidence'
```

**Frontend:** in a second terminal, `cd web && npm install && npm run dev`, then open http://localhost:5173. The Ask page replays recorded examples without any model calls, and has a Live tab that streams each pipeline step. See [`web/README.md`](web/README.md).

**Postgres demo:** `docker compose up` starts Postgres with the demo data and a read-only role, plus the API. Inside Docker, set `[gateway] url = "http://host.docker.internal:<port>"` to reach a gateway running on your machine.

## Your own data and your own key

On the Live tab, visitors can:

- **Upload a CSV, Excel or SQLite file** (up to 10 MB). It becomes a private, temporary, read-only SQLite database under an unguessable id, never listed, and deleted after 60 minutes or on restart. CSV and Excel are copied into a database built by the server; SQLite files are accepted only without triggers or virtual tables and are opened read-only with `trusted_schema` off. Code: `t2s/uploads.py`.
- **Ask 3 free live questions a day** on the site's gateway key, then follow a step-by-step guide to add their own free Gemini key (optionally Groq or OpenRouter). Keys stay in the browser, travel as `X-Provider-Key-*` headers with that visitor's questions only, and are never stored. Candidates whose provider the visitor has no key for are moved to one they have, so their questions never fall back to the site's quota. Code: `t2s/byok.py`.

Limits live in `[api]` and `[uploads]` in the config. The Privacy page (`web/src/Privacy.jsx`) describes exactly this behaviour; keep it in step when changing it.

## Evaluation

```bash
make eval-demo                                   # 12 demo questions
# BIRD dev: download from https://bird-bench.github.io/ into ./bird
python -m eval.run --dataset bird/dev.json --db-root bird/dev_databases --limit 300 --name dev300
python -m eval.calibrate runs/dev300 --target-accuracy 0.9
python -m eval.ablate --dataset bird/dev.json --db-root bird/dev_databases --limit 200
```

Runs are resumable and land in `runs/<name>/` (`results.jsonl`, `traces.jsonl`, `summary.json`, `report.md`, charts). Every run reports three baselines for free: first candidate, majority vote and oracle. See [`docs/evaluation.md`](docs/evaluation.md).

## Layout

```
t2s/            the pipeline (retrieval, generate, execute, verify, confidence)
api/            FastAPI server (JSON + Server-Sent Events per pipeline step)
eval/           BIRD runner, metrics, ablations, calibration, reports
finetune/       LoRA fine-tuning of a small model + serving through the gateway
scripts/        demo database generator
data/demo/      demo SQLite DB, Postgres dump, 12 BIRD-format questions
docker/         Postgres init with a read-only role
docs/           design decisions, evaluation guide, bug journal
web/            frontend (React + Vite)
tests/          offline tests with a scripted fake LLM
```

## Requirements

Python 3.11+. An OpenAI-compatible LLM endpoint (built for my LLM Gateway, which adds caching, free-tier-aware routing and fallback). Fine-tuning needs a GPU (a free Kaggle/Colab T4 is enough for a 1.5B model).
