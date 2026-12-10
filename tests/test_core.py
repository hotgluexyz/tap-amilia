"""HTTP contract tests: synthetic responses exercise the actual SDK request loop."""

import base64
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import jsonschema
import pytest
import responses
from hotglue_singer_sdk.exceptions import ConfigValidationError, FatalAPIError, RetriableAPIError

from tap_amilia.client import AUTH_URL
from tap_amilia.tap import TapAmilia

CONFIG = {"username": "fixture-user", "password": "fixture-password", "org_identifier": "fixture"}


@pytest.fixture
def tap():
    return TapAmilia(config=CONFIG)


@pytest.fixture
def http():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:

        def auth(request):
            expected = base64.b64encode(b"fixture-user:fixture-password").decode()
            assert request.headers["Authorization"] == f"Basic {expected}"
            return 200, {}, json.dumps({"Token": "fixture-token"})

        mock.add_callback(responses.GET, AUTH_URL, callback=auth, content_type="application/json")
        yield mock


def page(items, next_url=None, total=10):
    return {"Items": items, "Paging": {"TotalCount": total, "Next": next_url}}


def register(http, stream, body, status=200, headers=None):
    http.get(stream.get_url(None), json=body, status=status, headers=headers)


def test_offline_discovery_and_defaults(tap):
    with responses.RequestsMock():
        catalog = tap.catalog_dict
    assert {s["stream"] for s in catalog["streams"]} == {
        "persons",
        "memberships",
        "memberships_sold",
        "journal_entries",
        "ledger_codes",
    }
    for stream in tap.streams.values():
        incremental = stream.name == "journal_entries"
        assert stream.replication_method == ("INCREMENTAL" if incremental else "FULL_TABLE")
        expected_keys = ["Id", "InvoiceItemId"] if stream.name == "memberships_sold" else ["Id"]
        assert stream.primary_keys == expected_keys
        assert stream.replication_key == ("EffectiveDate" if incremental else None)
        assert stream.config["per_page"] == 200
        assert stream.config["start_date"] == "2000-01-01"
        assert stream.config["show_archived"] is False
        assert stream.config["show_hidden"] is False


@pytest.mark.parametrize(
    "change",
    [
        {"username": ""},
        {"password": ""},
        {"org_identifier": ""},
        {"org_identifier": "../foreign"},
        {"org_identifier": "user@evil"},
        {"language": "es"},
        {"per_page": 4},
        {"per_page": 501},
        {"per_page": 5.5},
        {"per_page": "100"},
    ],
)
def test_invalid_config(change):
    with pytest.raises(ConfigValidationError):
        TapAmilia(config={**CONFIG, **change})


@pytest.mark.parametrize("missing", ["username", "password", "org_identifier"])
def test_required_config(missing):
    with pytest.raises(ConfigValidationError):
        TapAmilia(config={k: v for k, v in CONFIG.items() if k != missing})


@pytest.mark.parametrize(
    "name", ["persons", "memberships", "memberships_sold", "journal_entries", "ledger_codes"]
)
def test_multiple_pages_including_empty_with_next(tap, http, name):
    stream = tap.streams[name]
    base = stream.get_url(None)
    rows = [{"Id": 1}, {"Id": 2}]
    if name == "memberships_sold":
        rows = [{"Id": 1, "InvoiceItemId": 11}, {"Id": 2, "InvoiceItemId": 12}]
    register(http, stream, page([rows[0]], base + "?page=2&perPage=200"))
    register(http, stream, page([], base + "?page=3&perPage=200"))
    register(http, stream, page([rows[1]], None))
    assert list(stream.get_records(None)) == rows
    for call in http.calls:
        if call.request.url == AUTH_URL:
            continue
        assert call.request.headers["Authorization"] == "Bearer fixture-token"
        params = parse_qs(urlsplit(call.request.url).query)
        if name == "memberships_sold":
            assert params["from"] == ["2000-01-01"]
        elif name == "journal_entries":
            assert params["from"] == ["2000-01-01"]
            assert params["to"] == [datetime.now(timezone.utc).date().isoformat()]
        elif name == "memberships":
            assert params["showHidden"] == ["false"]
            assert params["showActiveonly"] == ["false"]
        else:
            assert params["showArchived"] == ["false"]
        assert "page" in params
        assert params["perPage"] == ["200"]


def test_custom_start_date_and_french(http):
    tap = TapAmilia(config={**CONFIG, "start_date": "1990-01-01", "language": "fr"})
    stream = tap.streams["memberships_sold"]
    register(
        http,
        stream,
        page([{"Id": 1, "InvoiceItemId": 11}], stream.get_url(None) + "?page=2&from=2026-01-01"),
    )
    register(http, stream, page([{"Id": 2, "InvoiceItemId": 12}]))
    assert len(list(stream.get_records(None))) == 2
    for call in http.calls:
        if call.request.url != AUTH_URL:
            assert "/fr/org/fixture/" in call.request.url
            assert parse_qs(urlsplit(call.request.url).query)["from"] == ["1990-01-01"]


def test_show_archived_true(http):
    tap = TapAmilia(config={**CONFIG, "show_archived": True})
    stream = tap.streams["persons"]
    register(http, stream, page([{"Id": 1}]))
    assert list(stream.get_records(None)) == [{"Id": 1}]
    for call in http.calls:
        if call.request.url != AUTH_URL:
            assert parse_qs(urlsplit(call.request.url).query)["showArchived"] == ["true"]


def test_show_hidden_true(http):
    tap = TapAmilia(config={**CONFIG, "show_hidden": True})
    stream = tap.streams["memberships"]
    register(http, stream, page([{"Id": 1}]))
    assert list(stream.get_records(None)) == [{"Id": 1}]
    for call in http.calls:
        if call.request.url != AUTH_URL:
            params = parse_qs(urlsplit(call.request.url).query)
            assert params["showHidden"] == ["true"]
            assert params["showActiveonly"] == ["false"]


@pytest.mark.parametrize(
    ("bookmark", "expected_from"),
    [("2026-12-08T06:30:03.187-05:00", "2026-12-07"), ("2026-03-01T00:00:00-05:00", "2026-02-28")],
)
def test_journal_entries_resume_one_day_before_bookmark(http, bookmark, expected_from):
    state = {
        "bookmarks": {
            "journal_entries": {
                "replication_key": "EffectiveDate",
                "replication_key_value": bookmark,
            }
        }
    }
    tap = TapAmilia(config={**CONFIG, "start_date": "2026-01-01"}, state=state)
    stream = tap.streams["journal_entries"]
    register(http, stream, page([]))
    stream.sync()
    params = parse_qs(urlsplit(http.calls[-1].request.url).query)
    assert params["from"] == [expected_from]


def test_journal_entries_never_start_before_start_date(http):
    state = {
        "bookmarks": {
            "journal_entries": {
                "replication_key": "EffectiveDate",
                "replication_key_value": "2026-12-01T00:00:00-05:00",
            }
        }
    }
    tap = TapAmilia(config={**CONFIG, "start_date": "2026-12-01"}, state=state)
    stream = tap.streams["journal_entries"]
    register(http, stream, page([]))
    stream.sync()
    assert parse_qs(urlsplit(http.calls[-1].request.url).query)["from"] == ["2026-12-01"]


@pytest.mark.parametrize("terminal", [None, ""])
def test_final_empty_page(tap, http, terminal):
    stream = tap.streams["persons"]
    register(http, stream, page([], terminal, total=0))
    assert list(stream.get_records(None)) == []


def test_renewals_are_distinct_purchase_records(tap, http):
    stream = tap.streams["memberships_sold"]
    register(http, stream, page([{"Id": 1, "InvoiceItemId": 11}], stream.get_url(None) + "?page=2"))
    register(http, stream, page([{"Id": 1, "InvoiceItemId": 12}]))
    assert list(stream.get_records(None)) == [
        {"Id": 1, "InvoiceItemId": 11},
        {"Id": 1, "InvoiceItemId": 12},
    ]


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("auth", [True, False])
def test_auth_errors_fail_without_retry(tap, http, status, auth):
    stream = tap.streams["persons"]
    if auth:
        http.replace(responses.GET, AUTH_URL, status=status, json={"error": "denied"})
    else:
        register(http, stream, {}, status=status)
    with pytest.raises(FatalAPIError):
        list(stream.get_records(None))


@pytest.mark.parametrize("body", [{}, {"Token": None}, {"Token": ""}, {"Token": 1}, []])
def test_invalid_token(tap, http, body):
    http.replace(responses.GET, AUTH_URL, json=body)
    with pytest.raises(FatalAPIError, match="Token"):
        list(tap.streams["persons"].get_records(None))


def test_429_retries_then_gives_up(tap, http, monkeypatch):
    waits = []
    monkeypatch.setattr("backoff._sync.time.sleep", waits.append)
    stream = tap.streams["persons"]
    register(http, stream, {}, status=429)
    with pytest.raises(RetriableAPIError):
        list(stream.get_records(None))
    assert len(waits) == 4


def test_auth_retry_and_recovery(tap, http, monkeypatch):
    monkeypatch.setattr("backoff._sync.time.sleep", lambda _: None)
    http.replace(responses.GET, AUTH_URL, status=429)
    http.get(AUTH_URL, json={"Token": "fixture-token"})
    stream = tap.streams["persons"]
    register(http, stream, {}, status=500)
    register(http, stream, page([{"Id": 1}]))
    assert list(stream.get_records(None)) == [{"Id": 1}]


def test_identical_next_token_raises(tap, http):
    stream = tap.streams["persons"]
    base = stream.get_url(None)
    next_url = base + "?page=2&perPage=200"
    register(http, stream, page([{"Id": 1}], next_url))
    register(http, stream, page([{"Id": 2}], next_url))
    with pytest.raises(RuntimeError, match="Loop detected"):
        list(stream.get_records(None))


def test_singer_nested_schema_and_record_contract(tap, http, capsys):
    fixtures = {
        "persons": {
            "Id": 1,
            "AccountId": 5,
            "Memberships": [{"Id": 10}],
            "Contacts": [{"Id": 2, "Type": "Emergency"}],
            "Address": {"City": "Synthetic", "Latitude": 45.2},
        },
        "memberships": {
            "Id": 10,
            "IsArchived": True,
            "Price": 10.5,
            "MultiPersonMembership": {
                "FixedDates": {"ExpirationDate": "2030-01-01"},
                "Merchandise": [{"Id": 8, "Name": "Fixture"}],
            },
        },
        "memberships_sold": {
            "Id": 100,
            "InvoiceItemId": 1000,
            "MembershipId": 10,
            "Person": {"Id": 1},
            "Membership": {"Id": 10, "Name": "Fixture"},
            "ExpirationDate": None,
            "State": "Active",
        },
        "journal_entries": {
            "Id": 608476559,
            "EffectiveDate": "2026-12-01T00:00:00-05:00",
            "LedgerEntry": {"Id": 7, "Code": "0004", "Title": "Deferred revenues"},
            "Amount": 5.25,
            "PostingType": "Debit",
            "Invoice": {"Id": 47528338},
            "Payment": None,
            "IsCorrection": False,
            "GroupType": "ServiceRendered",
            "Details": [
                {
                    "Id": 108706317,
                    "Amount": 5.25,
                    "PostingType": "Debit",
                    "RevenueLedger": {
                        "Id": 8,
                        "Code": "02-01-0-180",
                        "Title": "Membership Revenue",
                    },
                    "ContraRevenueLedger": None,
                }
            ],
        },
        "ledger_codes": {
            "Id": 8,
            "Code": "02-01-0-180",
            "Title": "Membership Revenue",
            "LedgerType": "Revenue",
            "IsArchived": False,
            "IsSystemGenerated": False,
        },
    }
    for name, record in fixtures.items():
        stream = tap.streams[name]
        register(http, stream, page([record]))
        jsonschema.validate(record, stream.schema)
    tap.sync_all()
    messages = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    schemas = {m["stream"]: m for m in messages if m["type"] == "SCHEMA"}
    records = {m["stream"]: m["record"] for m in messages if m["type"] == "RECORD"}
    assert set(schemas) == set(fixtures)
    for name, expected in fixtures.items():
        assert schemas[name]["key_properties"] == tap.streams[name].primary_keys
        assert records[name] == expected
        jsonschema.validate(records[name], schemas[name]["schema"])
