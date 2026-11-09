# tap-amilia

Minimal Amilia v3 Singer tap using `hotglue-singer-sdk`. Python **3.10**.

## Configuration

| Setting | Required | Default | Contract |
|---|---|---|---|
| `username` | yes | — | Amilia API username (secret) |
| `password` | yes | — | Amilia API password (secret) |
| `org_identifier` | yes | — | Organization numeric ID or URL slug (letters, digits, `_`, `-`) |
| `language` | no | `en` | `en` or `fr` |
| `per_page` | no | `200` | Integer from 5 through 500 |
| `start_date` | no | `2000-01-01` | Inclusive purchase-history lower bound, `YYYY-MM-DD` (not an incremental bookmark) |

Store credentials and outputs only in ignored `.secrets/`. Example `.secrets/config.json`:

```json
{
  "username": "YOUR_USERNAME",
  "password": "YOUR_PASSWORD",
  "org_identifier": "your-organization",
  "language": "en",
  "per_page": 200
}
```

The host is fixed to `https://app.amilia.com`; there is no configurable API host.
Authentication is a GET to `/api/v3/authenticate` with HTTP Basic credentials.
The response `Token` is cached for the tap instance and used as a Bearer token.
Discovery requires configuration but makes **no API calls**. Authentication errors
fail immediately; no automatic credential refresh or invented token-expiry policy.
Environment config is available with `--config ENV`; see `.env.example`.

## Stream contract

All endpoints have prefix `/api/v3/{language}/org/{org_identifier}`.
All streams use **FULL_TABLE**, integer primary keys, no replication key,
no incremental bookmarks and no deletions/tombstones. Each run re-reads the
configured purchase-history range. Sold memberships always send `from=start_date`
to avoid Amilia's last-30-days default. Definitions include hidden/inactive entries
(`showHidden=true`, `showActiveonly=false`); persons include archived entries
(`showArchived=true`) for downstream filtering. These filters persist on every page.

| Stream | Endpoint | Primary key | Meaning |
|---|---|---|---|
| `persons` | `/persons` | `Id` | Persons, account/owner IDs, contact details, address, and `Memberships[].Id` |
| `memberships` | `/memberships` | `Id` | Membership definitions, price, restrictions and duration configuration |
| `memberships_sold` | `/memberships/sold` | `Id`, `InvoiceItemId` | Purchases with `MembershipId`, `Person.Id`, `EffectiveDate`, nullable `ExpirationDate`, and `State` |

Sold `Id` is **not unique across full purchase history**: live v3 returns renewals
with the same `Id` but different invoice items and purchase dates. The composite
key preserves those occurrences rather than silently overwriting renewals.

`persons.Memberships[].Id` references a **membership definition**, not a sold
membership ID. Join sold memberships to persons via `Person.Id`, and to definitions
via `MembershipId` (also exposed as `Membership.Id`). Expiration belongs to the
sold membership; never infer it from a person's membership reference or assume
that null means expired. Dates remain API strings (date-only and offset timestamps
are both preserved). All sample fields are explicitly typed, including nested
objects and array items. Nested data remains structured in Singer JSON, not
double-encoded JSON strings; downstream targets may serialize these to JSON.

Pagination uses the `Items` / `Paging.TotalCount` / `Paging.Next` envelope, following
the absolute `Next` URL until **explicit null or empty string** (the terminal marker
observed on live v3), retaining required filters, including after empty pages.
Missing/malformed paging is fatal rather than silently truncating data.
The next URL must retain the HTTPS origin and exact organization/stream path;
redirects are rejected before any redirected authenticated request. Repeated URLs
and page results fail instead of looping. TotalCount is diagnostic, not a stopping
condition (the dataset may change while reading).

429 and transient network/5xx failures have at most **5 attempts**. Numeric or
HTTP-date `Retry-After` is honored without shortening the wait; a delay over
300 seconds fails for operator intervention. Otherwise use bounded exponential
backoff with jitter. Requests time out after 60 seconds. Logs do not include
credentials, tokens, response bodies or individual records.

## Install, discover and sync

```bash
uv venv --python 3.10 --seed .venv
uv pip install --python .venv/bin/python -e . pytest responses ruff
mkdir -p .secrets
.venv/bin/tap-amilia --config .secrets/config.json --discover > .secrets/catalog.json
```

Select the intended streams and fields in the discovered Singer catalog, e.g.
with Hotglue's `singer-discover` utility in an isolated tool environment, and save
`.secrets/catalog-selected.json`. To select every discovered stream and field:

```bash
.venv/bin/python - <<'PY'
import json
from pathlib import Path
catalog = json.loads(Path('.secrets/catalog.json').read_text())
for stream in catalog['streams']:
    for entry in stream['metadata']:
        entry['metadata']['selected'] = True
Path('.secrets/catalog-selected.json').write_text(json.dumps(catalog, indent=2))
PY
```

```bash
(cd .secrets && ../.venv/bin/tap-amilia --config config.json \
  --catalog catalog-selected.json > data.singer 2> sync.log)
.venv/bin/python -m pytest -q > .secrets/pytest.log 2>&1
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Run extraction from `.secrets/` so any SDK-generated exception reports also stay
private. Do not install `singer-python` alongside the SDK's
`pipelinewise-singer-python`; the packages share a Python namespace.

Tests use synthetic HTTP fixtures without live credentials and cover auth,
pagination, unsafe URLs/redirects, retries, config validation and typed nested
Singer output. API reference: <https://app.amilia.com/api/docs/v3>.

## License

MIT — see `LICENSE`.
