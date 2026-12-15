# tap-amilia

Minimal Amilia v3 Singer tap using `hotglue-singer-sdk`. Python **3.10**.

## Configuration

| Setting | Required | Default | Contract |
|---|---|---|---|
| `username` | yes | — | Amilia API username |
| `password` | yes | — | Amilia API password |
| `org_identifier` | yes | — | Organization numeric ID or URL slug (letters, digits, `_`, `-`) |
| `language` | no | `en` | `en` or `fr` |
| `per_page` | no | `200` | Integer from 5 through 500 |
| `start_date` | no | `2000-01-01` | Inclusive lower bound, `YYYY-MM-DD`, for `memberships_sold` purchase history and the first `journal_entries` sync |
| `show_archived` | no | `false` | Include archived persons on the `persons` stream (`showArchived`) |
| `show_hidden` | no | `false` | Include hidden membership definitions on the `memberships` stream (`showHidden`) |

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
The response `Token` is cached per stream authenticator and used as a Bearer token.
Discovery requires configuration but makes **no API calls**.

## Stream contract

All endpoints have prefix `/api/v3/{language}/org/{org_identifier}`.
`journal_entries` is **INCREMENTAL** on `EffectiveDate`; every other stream is
**FULL_TABLE** because its endpoint has no safe updated-since filter. Sold memberships
always send `from=start_date` to avoid Amilia's last-30-days default. Definitions include
hidden/inactive entries (`showActiveonly=false`, plus `showHidden` from config
`show_hidden`); persons send `showArchived` from config `show_archived`. Both visibility
flags default false.

| Stream | Endpoint | Primary key | Meaning |
|---|---|---|---|
| `persons` | `/persons` | `Id` | Persons, account/owner IDs, contact details, address, and `Memberships[].Id` |
| `memberships` | `/memberships` | `Id` | Membership definitions, price, restrictions and duration configuration |
| `memberships_sold` | `/memberships/sold` | `Id`, `InvoiceItemId` | Purchases with `MembershipId`, `Person.Id`, `EffectiveDate`, nullable `ExpirationDate`, and `State` |
| `journal_entries` | `/JournalEntries` | `Id` | One-sided sub-ledger postings: `EffectiveDate`, `LedgerEntry`, `Amount`, `PostingType`, invoice/payment/account references, `IsCorrection`, `GroupType`, and `Details[]` |
| `ledger_codes` | `/Ledgercodes` | `Id` | Active ledger codes (`showArchived=false`) with `Code`, `Title`, and `LedgerType` |

Journal entries are windowed by `from`/`to` dates. `from` is `start_date` on the first
sync, then the day before the `EffectiveDate` bookmark, because entries for a day keep
arriving until it ends in the organization's time zone. `to` is today (UTC): Amilia
schedules revenue recognition entries in advance and returns them when `to` is omitted.
Each entry posts one side; summing `Amount` signed by `PostingType` over a day nets to
zero. `Details` break an entry's amount down by revenue/deferred/contra ledgers and do
not post separately.

Sold `Id` is **not unique across full purchase history**: renewals share `Id` with
different invoice items. The composite key preserves those occurrences.

`persons.Memberships[].Id` references a **membership definition**, not a sold
membership ID. Join sold memberships to persons via `Person.Id`, and to definitions
via `MembershipId` (also exposed as `Membership.Id`). Prefer `memberships.Name`
for membership level description; `sold.Membership.Name` often includes a person prefix.

Pagination uses the `Items` / `Paging.Next` envelope. The tap reads `page` from the
absolute Next URL and continues until Next is null or empty. Filters are reapplied
on every reconstructed page. 429 and transient failures use the SDK's default
exponential backoff (up to 5 attempts).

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
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Run extraction from `.secrets/` so any SDK-generated exception reports also stay
private. Do not install `singer-python` alongside the SDK's
`pipelinewise-singer-python`; the packages share a Python namespace.

Tests use synthetic HTTP fixtures without live credentials and cover auth,
pagination, filters, config validation and typed nested Singer output.
API reference: <https://app.amilia.com/apidocs/ApiDocs/V3Org-2.html>.

## License

MIT — see `LICENSE`.
