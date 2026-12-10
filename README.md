# Parcel Tracking Service

A service that tracks all shop shipments with Nova Poshta and Ukrposhta, keeps the status history of every parcel, emails customers, reminds them about parcels waiting at a pickup point, flags parcels at risk of being returned, and notifies the shop through reliable webhooks.

Stack: Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, PostgreSQL 16, httpx, aiosmtplib, Docker Compose.

## Features

| Requirement | Implementation |
|---|---|
| Shipment registration | `POST /api/v1/shipments` (idempotent by carrier + tracking number), CSV import `POST /api/v1/shipments/import` |
| Status tracking | Background poller asks carrier APIs in batches (Nova Poshta: up to 100 TTNs per request), respects a minimum interval between requests, adapts the polling interval to the status and stops polling received or returned parcels |
| Unified statuses | `created`, `in_transit`, `at_office`, `received`, `returned` mapped from carrier codes (`app/carriers/novaposhta.py`, `app/carriers/ukrposhta.py`) |
| Customer emails | Sent through a persistent outbox with retries; the set of statuses that trigger an email is configurable at runtime via `PUT /api/v1/settings/notifications` |
| Pickup reminders | 3 days at a pickup point: reminder email (once). 5 days: `return_risk` flag plus `shipment.return_risk` webhook |
| Shop webhooks | Persistent outbox, HMAC-SHA256 signature, exponential backoff retries for 72 hours, strict per-shipment ordering, nothing is lost while the shop is down |
| Support API | Search by tracking number, order number or phone (any format), at-risk list, statistics for a period |

## Architecture

```
            +--------------------+         +----------------------+
 Shop ----->|  api (FastAPI)     |<------->|                      |
 Support -->|  /api/v1/...       |         |     PostgreSQL       |
            +--------------------+         |  shipments           |
                                           |  status_events       |
            +--------------------+         |  email_messages      |
            |  worker            |<------->|  webhook_deliveries  |
            |  poll:nova_poshta  |         |  app_settings        |
            |  poll:ukrposhta    |         +----------------------+
            |  reminders         |
            |  emails  ----------+----> SMTP
            |  webhooks ---------+----> Shop webhook endpoint
            +---------+----------+
                      |
                      v
          Nova Poshta / Ukrposhta APIs
```

* `api` and `worker` are separate processes built from the same image. Several workers can run in parallel: all queues are claimed with `SELECT ... FOR UPDATE SKIP LOCKED`.
* A status change, its history record, the email and the webhook are written in one transaction (transactional outbox), so an event cannot be lost between the database and delivery.
* Webhooks for one shipment are delivered strictly in order: a later event waits until the earlier one is delivered. When the shop is unreachable the dispatcher stops the current round after the first connection error, so an outage does not burn retries of the whole queue.

### Polling and carrier limits

* Each shipment has `next_poll_at`. The poller claims due shipments per carrier in batches (`NOVAPOSHTA_BATCH_SIZE`, max 100; `UKRPOSHTA_BATCH_SIZE`) and sends one request per batch.
* Requests to one carrier are spaced by `*_MIN_REQUEST_INTERVAL_SECONDS`.
* Polling intervals depend on the status: `POLL_INTERVAL_CREATED_MINUTES` (60), `POLL_INTERVAL_IN_TRANSIT_MINUTES` (30), `POLL_INTERVAL_AT_OFFICE_MINUTES` (120).
* On a carrier error the batch is retried after `POLL_ERROR_BACKOFF_MINUTES`.
* `received` and `returned` parcels are no longer polled. Parcels older than `POLL_STOP_AFTER_DAYS` (60) are not polled either.

### Status mapping

| Unified | Nova Poshta `StatusCode` | Ukrposhta `event` |
|---|---|---|
| `created` | 1 | 10100, other `1xxxx` |
| `in_transit` | 4, 41, 5, 6, 12, 101, 104, 111, 112 | 20700, 20800, 20900, 21500, 31100-31300, other `2xxxx`/`3xxxx` |
| `at_office` | 7, 8, 14 | 21700, 48000 |
| `received` | 9, 10, 11, 106 | 41000, 41010, 41020 |
| `returned` | 102, 103, 105, 108 | 10600, 10700, or an event name / reason mentioning a return or refusal |

Unknown codes are stored in the history but do not change the unified status. Verify the Ukrposhta event codes against the current documentation of your contract; the mapping lives in one dictionary.

## Quick start

```bash
cp .env.example .env
docker compose up -d --build
```

| Service | URL |
|---|---|
| API and Swagger UI | http://localhost:8100/docs |
| Mailpit (caught emails) | http://localhost:8126 |
| Carrier API mock | http://localhost:8180/docs |
| Shop webhook receiver mock | http://localhost:9100/events |

Host ports can be changed with `API_HOST_PORT`, `DB_HOST_PORT`, `MAILPIT_UI_HOST_PORT`, `MAILPIT_SMTP_HOST_PORT`, `MOCK_CARRIERS_HOST_PORT`, `MOCK_SHOP_HOST_PORT`.

All requests need the `X-API-Key` header (`API_KEYS`, comma separated, default `dev-api-key`).

The Compose setup is tuned for a demo: the poller ticks every 10 seconds, polling intervals are 1 minute, the webhook backoff is capped at 60 seconds. Production defaults are in `app/config.py`.

## Configuration

All settings come from environment variables (or `.env`). Carrier credentials are never stored in the code:

| Variable | Description |
|---|---|
| `NOVAPOSHTA_API_KEY` | Nova Poshta API key |
| `NOVAPOSHTA_API_URL` | Defaults to `https://api.novaposhta.ua/v2.0/json/`; Compose points it to the mock |
| `UKRPOSHTA_API_TOKEN` | Ukrposhta status tracking bearer token |
| `UKRPOSHTA_API_URL` | Defaults to `https://www.ukrposhta.ua/status-tracking/0.0.1` |
| `API_KEYS` | API keys for the shop and the support team |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | Shop endpoint and HMAC secret |
| `NOTIFY_STATUSES` | Initial set of statuses that trigger emails (can be changed through the API) |
| `SMTP_*`, `EMAIL_FROM` | SMTP server |
| `REMINDER_AFTER_DAYS`, `RETURN_RISK_AFTER_DAYS` | Defaults 3 and 5 |

To use the real carriers, set `NOVAPOSHTA_API_URL` and `UKRPOSHTA_API_URL` to the official URLs and provide real keys.

## API

### Register a shipment (shop)

```bash
curl -X POST localhost:8100/api/v1/shipments \
  -H 'X-API-Key: dev-api-key' -H 'Content-Type: application/json' \
  -d '{"carrier":"nova_poshta","tracking_number":"20450000000101","order_number":"ORD-1","customer_phone":"+380 67 555 11 22","customer_email":"olena@example.com"}'
```

`carrier` accepts `nova_poshta` / `np` and `ukrposhta` / `up`. Repeating the call for the same carrier and tracking number updates the order data and returns `"created": false`.

### Import from CSV

```bash
curl -X POST localhost:8100/api/v1/shipments/import -H 'X-API-Key: dev-api-key' -F file=@samples/shipments.csv
```

Columns: `carrier, tracking_number (or ttn), order_number (or order), phone, email`. Comma, semicolon and tab delimiters are detected automatically. The response lists created, updated and failed rows with error details.

### Support

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/shipments?phone=0675551122` | Search by phone (any format) |
| GET | `/api/v1/shipments?tracking_number=...` / `?order_number=...` / `?q=...` | Search by tracking number, order number or any of them |
| GET | `/api/v1/shipments/{id}` | Shipment with full status history |
| POST | `/api/v1/shipments/{id}/refresh` | Ask the carrier right now |
| GET | `/api/v1/shipments/at-risk` | Parcels with the return risk flag |
| GET | `/api/v1/stats?date_from=2026-12-01&date_to=2026-12-31` | Registered, shipped, delivered, returned, average delivery time in hours |
| GET/PUT | `/api/v1/settings/notifications` | Statuses that trigger customer emails |
| GET | `/api/v1/webhooks/deliveries?status=pending` | Webhook queue for troubleshooting |

### Webhook format

```http
POST {WEBHOOK_URL}
X-Webhook-Id: 0d6c...
X-Webhook-Event: shipment.status_changed
X-Webhook-Attempt: 1
X-Webhook-Signature: sha256=<hex HMAC-SHA256 of the raw body with WEBHOOK_SECRET>

{
  "event_id": "0d6c...",
  "event_type": "shipment.status_changed",
  "occurred_at": "2026-12-10T11:36:33+00:00",
  "previous_status": "in_transit",
  "shipment": {
    "id": 1, "carrier": "nova_poshta", "tracking_number": "20450000000101", "order_number": "ORD-1",
    "status": "at_office", "status_label": "Arrived at pickup point",
    "carrier_status_code": "7", "carrier_status_text": "...", "return_risk": false
  }
}
```

Events: `shipment.status_changed`, `shipment.return_risk`. Any `2xx` response confirms delivery. Delivery is at least once, so the shop should deduplicate by `event_id`.

## Acceptance walkthrough

The carrier mock auto-advances every unknown tracking number `created -> in_transit -> at_office` every `MOCK_AUTO_ADVANCE_SECONDS` (60). A status can also be forced, optionally in the past, with `PUT /admin/parcels/{carrier}/{number}`. Tracking numbers starting with `000` are reported as not found.

1. Register shipments and watch statuses change:
   ```bash
   curl -X POST localhost:8100/api/v1/shipments/import -H 'X-API-Key: dev-api-key' -F file=@samples/shipments.csv
   curl "localhost:8100/api/v1/shipments/1" -H 'X-API-Key: dev-api-key'
   ```
2. Simulate "arrived at the pickup point" and receive an email (open Mailpit at http://localhost:8126):
   ```bash
   curl -X PUT localhost:8180/admin/parcels/nova_poshta/20450000000001 -H 'Content-Type: application/json' -d '{"status":"at_office"}'
   ```
3. Simulate 3 days at the pickup point and receive a reminder. Use a parcel that is not yet at the pickup point, because the waiting time counts from the moment of arrival:
   ```bash
   curl -X POST localhost:8100/api/v1/shipments -H 'X-API-Key: dev-api-key' -H 'Content-Type: application/json' \
     -d '{"carrier":"ukrposhta","tracking_number":"0500100000201","order_number":"ORD-3","customer_email":"maria@example.com"}'
   curl -X PUT localhost:8180/admin/parcels/ukrposhta/0500100000201 -H 'Content-Type: application/json' -d '{"status":"at_office","days_ago":3.1}'
   ```
   With `"days_ago": 5.1` the parcel also appears in `GET /api/v1/shipments/at-risk`.
4. Turn off the shop, wait, turn it on, and check that all events arrived:
   ```bash
   docker compose stop mock-shop
   curl -X PUT localhost:8180/admin/parcels/nova_poshta/20450000000001 -H 'Content-Type: application/json' -d '{"status":"received"}'
   curl "localhost:8100/api/v1/webhooks/deliveries?status=pending" -H 'X-API-Key: dev-api-key'
   docker compose start mock-shop
   curl localhost:9100/events
   ```
5. Find a parcel by phone:
   ```bash
   curl "localhost:8100/api/v1/shipments?phone=067%20111%2022%2033" -H 'X-API-Key: dev-api-key'
   ```

## Tests

Tests never call the real carrier APIs: carrier and shop HTTP calls are mocked with `respx`, SMTP is replaced with a fake. They need PostgreSQL.

In Docker:

```bash
docker compose run --rm tests
```

Locally:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
docker compose up -d db
.venv/bin/pytest
```

`DATABASE_URL` defaults to `postgresql+asyncpg://parcel:parcel@localhost:55433/parcel_test`.

## Project layout

```
app/
  api/            HTTP routes and dependencies
  carriers/       Nova Poshta and Ukrposhta clients, status mapping, rate limiter
  services/       registration, CSV import, polling, tracking rules, reminders, delivery, stats
  config.py       settings from the environment
  models.py       database models
  main.py         API entry point
  worker.py       background worker entry point
mock_carriers/    carrier API mock for demos
mock_shop/        shop webhook receiver mock for demos
samples/          example CSV
tests/
```

Tables are created on startup. For schema evolution in production, add Alembic migrations.
