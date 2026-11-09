"""Amilia transport using the SDK's request, auth and pagination hooks."""

import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import cached_property
from typing import ClassVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import backoff
import requests
from hotglue_singer_sdk.authenticators import APIAuthenticatorBase
from hotglue_singer_sdk.exceptions import FatalAPIError
from hotglue_singer_sdk.streams import RESTStream

HOST = "https://app.amilia.com"
AUTH_URL = HOST + "/api/v3/authenticate"


class AmiliaAuthenticator(APIAuthenticatorBase):
    """Exchange Basic credentials once per tap, lazily (discovery is offline)."""

    def __init__(self, stream):
        super().__init__(stream)
        self.stream = stream

    @cached_property
    def token(self):
        request = requests.Request(
            "GET",
            AUTH_URL,
            auth=(self.config["username"], self.config["password"]),
            headers={"Accept": "application/json"},
        ).prepare()
        response = self.stream.request_decorator(self.stream._request)(request, None)
        try:
            token = response.json()["Token"]
        except (ValueError, KeyError, TypeError):
            raise FatalAPIError("Authentication response must contain Token") from None
        if not isinstance(token, str) or not token.strip():
            raise FatalAPIError("Authentication returned an invalid Token")
        return token

    @property
    def auth_headers(self):
        return {"Authorization": f"Bearer {self.token}"}


class AmiliaStream(RESTStream):
    """Full-table paginated stream; never trust a server-provided credential target."""

    primary_keys: ClassVar[list[str]] = ["Id"]
    replication_key = None
    records_jsonpath = "$.Items[*]"

    @property
    def url_base(self):
        return f"{HOST}/api/v3/{self.config['language']}/org/{self.config['org_identifier']}"

    @property
    def authenticator(self):
        return self._amilia_authenticator

    @property
    def timeout(self):
        return 60

    def validate_page_url(self, url):
        """Require the exact HTTPS origin and stream path before adding credentials."""
        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme == "https"
                and parsed.netloc == "app.amilia.com"
                and parsed.path == urlsplit(self.get_url(None)).path
                and not parsed.fragment
            )
        except ValueError:
            valid = False
        if not valid:
            raise FatalAPIError("Unsafe Paging.Next URL (origin or organization/stream path)")

    def prepare_request(self, context, next_page_token):
        if next_page_token is None:
            self._seen_pages = set()
            self._seen_results = set()
            self.page_count = 0
            url = self.get_url(context)
            params = {"page": 1, "perPage": self.config["per_page"]}
        else:
            url, params = next_page_token, {}
        self.validate_page_url(url)
        parsed = urlsplit(url)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query.update(params)
        # Preserve required visibility/history filters even if Next omits them.
        query.update(self.get_url_params(context, next_page_token))
        url = urlunsplit(parsed._replace(query=urlencode(query)))
        # Compare canonicalized queries too, so reordered query parameters cannot loop.
        parsed = urlsplit(url)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        key = (parsed.path, urlencode(sorted(query)))
        if key in self._seen_pages:
            raise FatalAPIError("Repeated pagination page URL")
        self._seen_pages.add(key)
        return self.build_prepared_request(
            method="GET",
            url=url,
            params={},
            headers={"Accept": "application/json"},
        )

    def _request(self, prepared_request, context):
        # SDK 1.x follows redirects by default. Reject them, including for Basic auth.
        response = self.requests_session.send(
            prepared_request,
            timeout=self.timeout,
            allow_redirects=False,
        )
        self.validate_response(response)
        return response

    def validate_response(self, response):
        self._retry_after = None
        if 300 <= response.status_code < 400:
            raise FatalAPIError("Amilia redirects are not permitted")
        if response.status_code == 429:
            value = response.headers.get("Retry-After")
            if value:
                try:
                    seconds = float(value)
                except ValueError:
                    try:
                        seconds = (
                            parsedate_to_datetime(value) - datetime.now(timezone.utc)
                        ).total_seconds()
                    except (ValueError, TypeError, OverflowError):
                        seconds = None
                if seconds is not None:
                    # Do not retry earlier than the server asks; fail on excessive waits.
                    if seconds > 300:
                        raise FatalAPIError("Retry-After exceeds maximum wait of 300 seconds")
                    self._retry_after = max(0, seconds)
        super().validate_response(response)

    def request_decorator(self, func):
        # backoff 1.x cannot pass exceptions into its wait generator. The SDK hook
        # stores Retry-After on validation; jitter must not shorten the server delay.
        return backoff.on_exception(
            self.backoff_wait_generator,
            self.backoff_exceptions(),
            max_tries=5,
            jitter=None,
            on_backoff=self.backoff_handler,
        )(func)

    def backoff_wait_generator(self):
        attempt = 0
        while True:
            delay = getattr(self, "_retry_after", None)
            yield delay if delay is not None else random.uniform(0, min(60, 2**attempt))
            attempt += 1

    def backoff_handler(self, details):
        self.logger.warning(
            "Retrying Amilia request after %.1fs (attempt %s/5)", details["wait"], details["tries"]
        )

    def parse_response(self, response):
        try:
            body = response.json()
        except ValueError:
            raise FatalAPIError("Amilia returned invalid JSON") from None
        if not isinstance(body, dict) or not isinstance(body.get("Items"), list):
            raise FatalAPIError("Expected an Items array")
        paging = body.get("Paging")
        if (
            not isinstance(paging, dict)
            or "Next" not in paging
            or type(paging.get("TotalCount")) is not int
            or paging["TotalCount"] < 0
        ):
            raise FatalAPIError("Expected Paging.TotalCount and explicit Paging.Next")
        next_url = paging["Next"]
        # Live v3 returns an empty string on final pages (also accept JSON null).
        if next_url is not None and next_url != "":
            if not isinstance(next_url, str):
                raise FatalAPIError("Paging.Next must be an absolute URL or null")
            self.validate_page_url(next_url)
        for row in body["Items"]:
            if not isinstance(row, dict) or any(
                type(row.get(key)) is not int for key in self.primary_keys
            ):
                raise FatalAPIError("Every Amilia record must contain integer primary keys")
        if body["Items"]:
            signature = tuple(
                sorted(tuple(row[key] for key in self.primary_keys) for row in body["Items"])
            )
            if signature in self._seen_results:
                raise FatalAPIError("Repeated pagination page results")
            self._seen_results.add(signature)
        self.page_count += 1
        self.logger.info(
            "%s page %s: %s records, total %s",
            self.name,
            self.page_count,
            len(body["Items"]),
            paging["TotalCount"],
        )
        yield from body["Items"]

    def get_next_page_token(self, response, previous_token):
        return response.json()["Paging"]["Next"]
