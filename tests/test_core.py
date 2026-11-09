"""HTTP contract tests: synthetic responses exercise the actual SDK request loop."""

import base64
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import parse_qs, urlsplit

import jsonschema
import pytest
import responses
from hotglue_singer_sdk.exceptions import ConfigValidationError, FatalAPIError, RetriableAPIError

from tap_amilia.client import AUTH_URL, HOST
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
    }
    for stream in tap.streams.values():
        assert stream.replication_method == "FULL_TABLE"
        expected_keys = ["Id", "InvoiceItemId"] if stream.name == "memberships_sold" else ["Id"]
        assert stream.primary_keys == expected_keys
        assert stream.replication_key is None
        assert stream.config["per_page"] == 200
        assert stream.config["start_date"] == "2000-01-01"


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
        {"start_date": "not-a-date"},
        {"start_date": "2026-02-30"},
    ],
)
def test_invalid_config(change):
    with pytest.raises(ConfigValidationError):
        TapAmilia(config={**CONFIG, **change})


@pytest.mark.parametrize("missing", ["username", "password", "org_identifier"])
def test_required_config(missing):
    with pytest.raises(ConfigValidationError):
        TapAmilia(config={k: v for k, v in CONFIG.items() if k != missing})


@pytest.mark.parametrize("name", ["persons", "memberships", "memberships_sold"])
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
    assert stream.page_count == 3
    for call in http.calls:
        if call.request.url == AUTH_URL:
            continue
        assert call.request.headers["Authorization"] == "Bearer fixture-token"
        params = parse_qs(urlsplit(call.request.url).query)
        if name == "memberships_sold":
            assert params["from"] == ["2000-01-01"]
        elif name == "memberships":
            assert params["showHidden"] == ["true"]
            assert params["showActiveonly"] == ["false"]
        else:
            assert params["showArchived"] == ["true"]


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


@pytest.mark.parametrize("terminal", [None, ""])
def test_final_empty_page(tap, http, terminal):
    stream = tap.streams["persons"]
    register(http, stream, page([], terminal, total=0))
    assert list(stream.get_records(None)) == []
    assert stream.page_count == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"Items": []},
        {"Items": [], "Paging": None},
        {"Items": [], "Paging": {}},
        {"Items": [], "Paging": {"TotalCount": 0}},
        {"Items": [], "Paging": {"Next": None}},
        {"Items": [], "Paging": {"TotalCount": "0", "Next": None}},
        page([], False),
        page([], 2),
        page(None),
        page([{}]),
        page([{"Id": "1"}]),
        page([], total=-1),
    ],
)
def test_malformed_envelopes_fail(tap, http, body):
    stream = tap.streams["persons"]
    register(http, stream, body)
    with pytest.raises(FatalAPIError):
        list(stream.get_records(None))


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/api/v3/en/org/fixture/persons?page=2",
        "http://app.amilia.com/api/v3/en/org/fixture/persons?page=2",
        HOST + "/api/v3/en/org/other/persons?page=2",
        HOST + "/api/v3/en/org/fixture/memberships?page=2",
        "https://app.amilia.com@evil.example/api/v3/en/org/fixture/persons",
        HOST + ":443/api/v3/en/org/fixture/persons?page=2",
        HOST + "/api/v3/en/org/fixture/persons?page=2#fragment",
        "/api/v3/en/org/fixture/persons?page=2",
    ],
)
def test_unsafe_next_rejected(tap, http, url):
    stream = tap.streams["persons"]
    register(http, stream, page([], url))
    with pytest.raises(FatalAPIError, match="Unsafe"):
        list(stream.get_records(None))


@pytest.mark.parametrize("auth", [True, False])
def test_redirect_rejected(tap, http, auth):
    stream = tap.streams["persons"]
    if auth:
        http.replace(
            responses.GET, AUTH_URL, status=302, headers={"Location": "https://evil.example/"}
        )
    else:
        register(http, stream, {}, status=302, headers={"Location": HOST + "/elsewhere"})
    with pytest.raises(FatalAPIError, match="redirects"):
        list(stream.get_records(None))


def test_nonconsecutive_url_loop(tap, http):
    stream = tap.streams["persons"]
    base = stream.get_url(None)
    register(http, stream, page([{"Id": 1}], base + "?page=2&perPage=200"))
    register(http, stream, page([{"Id": 2}], base + "?perPage=200&page=3"))
    register(http, stream, page([{"Id": 3}], base + "?perPage=200&page=2"))
    with pytest.raises(FatalAPIError, match="Repeated"):
        list(stream.get_records(None))


def test_repeated_page_content(tap, http):
    stream = tap.streams["persons"]
    register(http, stream, page([{"Id": 1}], stream.get_url(None) + "?page=2"))
    register(http, stream, page([{"Id": 1}]))
    with pytest.raises(FatalAPIError, match="Repeated"):
        list(stream.get_records(None))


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


@pytest.mark.parametrize("retry_after", ["2", "0", "invalid", None, "date"])
def test_retry_after_and_bounded_retries(tap, http, monkeypatch, retry_after):
    waits = []
    monkeypatch.setattr("backoff._sync.time.sleep", waits.append)
    stream = tap.streams["persons"]
    if retry_after == "date":
        retry_after = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=10))
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    register(http, stream, {}, status=429, headers=headers)
    with pytest.raises(RetriableAPIError):
        list(stream.get_records(None))
    assert len(waits) == 4
    if retry_after in ("2", "0"):
        assert waits == [float(retry_after)] * 4
    elif retry_after not in (None, "invalid"):
        assert all(8 < wait <= 10 for wait in waits)
    else:
        assert all(0 <= wait <= 2**i for i, wait in enumerate(waits))


def test_auth_retry_and_recovery(tap, http, monkeypatch):
    monkeypatch.setattr("backoff._sync.time.sleep", lambda _: None)
    http.replace(responses.GET, AUTH_URL, status=429, headers={"Retry-After": "0"})
    http.get(AUTH_URL, json={"Token": "fixture-token"})
    stream = tap.streams["persons"]
    register(http, stream, {}, status=500)
    register(http, stream, page([{"Id": 1}]))
    assert list(stream.get_records(None)) == [{"Id": 1}]


def test_excessive_retry_after_fails(tap, http):
    stream = tap.streams["persons"]
    register(http, stream, {}, status=429, headers={"Retry-After": "301"})
    with pytest.raises(FatalAPIError, match="maximum wait"):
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
