# Project #30 – Real-Time E-Commerce Analytics & Recommendation
Group 30, Ruaha Catholic University, Faculty of ICT.

## Run locally (Python 3.10+, standard library only)
    python -m unittest discover -s tests     # 28 tests
    python -m ecom.cli all                   # pipeline, SQL, evaluation, latency -> out/results.json
    python -m ecom.server --port 8000        # login required: usernames/passwords are printed at start
    python -m ecom.server --port 8000 --demo-users   # fixed demo passwords (local demos only)
    python -m ecom.server --port 8000 --no-auth      # prototype/demo mode: no login, everyone is admin
    python -m ecom.cli simulate --sessions 100 > events.jsonl

## Layout
- ecom/        schema, simulator, hot/cold path, recommender, evaluation, pipeline, API, Redis store
- lambdas/     ingest and processor handlers
- infra/       CDK stack (written, not deployed)
- warehouse/   Redshift schema and views (written, not run)
- frontend/    React 18 + Vite + Recharts dashboard (see frontend/README.md; not built here)
- dashboard/   plain-JS fallback dashboard served when frontend/dist does not exist
- streaming/   Kafka producer + PySpark Structured Streaming job (reference pipeline; written, not run)
- tests/       28 automated tests
- docs/        results.json from one local run (seed 7)

## Added after studying the sources (Bagam 2022 review, requirement lists, Kafka/PySpark reference pipeline)
- Optional channel / device / region on every event; every revenue metric can be sliced by them
- payment_failed events; alerts: payment-failure spike, revenue z-score anomaly, low stock (simulated inventory)
- Cold path pseudonymises user_id (keyed hash; set PSEUDO_SALT in a secret store)
- python -m ecom.server: "Simulate payment outage" button triggers the alert live

- Dashboard polish: LIVE / PAUSED / STALE / DISCONNECTED pill, scope labels on every card, events/sec and orders/min, smooth bars, Pause, Traffic burst and Reset buttons

## Login and roles (from the guide image)
A real system needs an admin login because live orders, conversion, revenue per minute, abandoned carts and stock alerts
are sensitive; local prototypes and demos often skip it (use --no-auth).

| Role | Sees / can do |
|---|---|
| Admin | Full dashboard, simulator controls and reset, users, ingest API key |
| Ops / Store Manager | Live orders, funnel, trending, alerts (stock, payments). Revenue figures hidden |
| Analyst (read-only) | Charts, breakdowns, recommendations, history. Cannot change anything |

Enforced on the SERVER (the UI only hides what the API would refuse): PBKDF2 password hashes, HMAC-signed session
cookie (HttpOnly, SameSite=Strict), revocable on sign-out, 5 failed logins lock a username+address for 5 minutes,
X-Requested-With header required on state-changing calls (CSRF), events ingestion needs the X-API-Key header.
Not covered: HTTPS (put it behind a TLS proxy before exposing it), password reset, MFA, persistent user storage
(users live in memory and are re-seeded at each start).

## Status
Run locally: everything under ecom/, tests, handlers (with fakes), API.
Written, not run: ecom/redis_store.py, infra/app.py, warehouse/redshift_schema.sql (need Redis / an AWS account).
All latency, throughput and recommendation figures are local, on simulated data.

## AWS (sandbox)
    pip install -r infra/requirements.txt
    cd infra && cdk bootstrap && cdk deploy     # optionally add ElastiCache and set REDIS_HOST
    python -m ecom.cli simulate | <POST lines to ApiUrl + /events>
Run warehouse/redshift_schema.sql in Redshift Serverless, then delete the stack.
