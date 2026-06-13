# Ecommerce Intelligence Backend

Backend for an ecommerce-intelligence SaaS (product discovery, competitive
intelligence, ad creative intelligence) built around a single crawled product
database and a transparent, cross-platform **trend score**.

**This repo is Phase 1: Foundation + Amazon-only Discovery.** Later-phase
crawlers (Shopify/AliExpress/Meta/TikTok), CLIP embeddings, and Qdrant search
exist as typed `TODO(phaseN)` stubs only.

## Stack

| Concern | Choice |
|---|---|
| API | FastAPI (async), Uvicorn |
| ORM | SQLAlchemy 2.0 — **dual engines**: async (asyncpg) for the API, sync (psycopg) for Celery |
| Migrations | Alembic |
| Database | PostgreSQL 16 + **TimescaleDB** (`product_signals` is a hypertable) |
| Queue / schedule | Celery workers + **RedBeat** (Redis-backed beat: no SPOF, no double-fire) |
| Monitoring | **Flower** (Celery UI) + structured JSON logs (structlog) |
| Vector DB | Qdrant (Phase 3 — client stub only) |
| Auth | Clerk JWT (networkless RS256 verify, `azp` allow-list) |
| Cache / pub-sub | Redis |

## Quick start

```bash
cp .env.example .env          # then edit secrets (Clerk, Bright Data, passwords)
docker compose up -d --build  # builds image; starts the whole stack
```

Startup is ordered automatically: `postgres`/`redis` become healthy → the
one-shot `migrate` service runs `alembic upgrade head` → `api`, `worker`, `beat`,
`flower` start.

| Service | URL |
|---|---|
| API | http://localhost:8000 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| Liveness | http://localhost:8000/health |
| Readiness (db+redis) | http://localhost:8000/health/ready |
| **Flower (monitoring)** | http://localhost:5555 (basic auth from `FLOWER_BASIC_AUTH`) |

## Monitoring & robustness

- **Flower** shows every task (crawl + score), live state, runtime, retries, and
  the RedBeat schedule. Scheduled crawls are first-class tasks — a silently
  stopped or CAPTCHA-blocked crawler is visible, not a blind spot.
- **RedBeat** stores the beat schedule in Redis with a lock; the `beat` container
  runs `restart: unless-stopped`, so a host crash self-heals without losing the
  schedule or double-firing.
- **Redis `appendonly`** persists the broker + schedule across restarts.
- **Healthchecks** on postgres, redis, api, and worker; `depends_on` conditions
  gate startup. Qdrant is intentionally *not* a health dependency in Phase 1.
- **structlog** emits JSON in non-dev environments — ready for shipping to a log
  aggregator. (Prometheus/Grafana is the natural next monitoring layer.)
- The Amazon crawler is **idempotent** (dedup by ASIN) with exponential backoff +
  jitter and back-off-on-CAPTCHA, so retries never multiply proxy spend.

## Trend score

Configurable weighted formula (weights live in `Settings`, never hardcoded):

```
0.35*ad_velocity + 0.20*amazon_bsr_velocity + 0.15*aliexpress_order_velocity
+ 0.15*shopify_store_adoption + 0.10*review_velocity + 0.05*cross_platform_bonus
```

Phase 1 feeds only `amazon_bsr_velocity`; the rest return a neutral 0 until their
sources land. Components are stored/returned separately so
`GET /api/v1/discovery/products/{id}/score-breakdown` can explain the ranking.

## Common commands

```bash
make up            # build + start stack
make logs          # tail api/worker/beat
make migrate       # apply migrations
make revision m="add X"   # autogenerate a migration (then READ it before applying)
make test          # pytest in the container
make typecheck     # mypy --strict
make lint          # ruff
make dashboard     # read-only data-inspection dashboard
```

## Inspection dashboard (dev tool)

A read-only Streamlit panel for eyeballing scraped data quality (headline
metrics, a filterable listing table with inline image thumbnails, and per-row
drill-in). Reads the dev DB via `SYNC_DATABASE_URL` from `.env`; never writes.

```bash
make dashboard                               # -> http://localhost:8501 (Docker)
streamlit run tools/inspection/dashboard.py  # if streamlit is installed locally
```

## Project layout

```
src/
  api/v1/{discovery,competitive,ads,watchlist,user,ws}.py   # routes
  api/deps.py                                               # auth + db deps
  core/{config,auth,db,redis,logging,errors}.py
  models/                                                   # SQLAlchemy 2.0
  schemas/                                                  # Pydantic v2 (camelCase wire)
  services/{discovery_service,trend_score_service,...}
  crawlers/{base,amazon,shopify*,aliexpress*,meta_ads*,tiktok_ads*}.py
  workers/{celery_app,crawl_tasks,score_tasks,embedding_tasks*,alert_tasks*}.py
  embeddings/{clip_model*,vector_store*}.py                 # *=Phase 3 stub
  main.py
alembic/versions/0001_initial_schema.py                    # all tables + hypertable
```

## Phase 1 definition of done

A frontend dev sends a valid Clerk JWT to `GET /api/v1/discovery/feed` and gets
real, ranked Amazon trending products. All endpoints the frontend is spec'd
against exist (live or typed stub) with the exact paths and camelCase response
shapes.
