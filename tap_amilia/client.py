"""Amilia REST client: Basic→Bearer auth and Paging.Next pagination."""

from __future__ import annotations

from functools import cached_property
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import requests
from hotglue_singer_sdk.authenticators import APIAuthenticatorBase
from hotglue_singer_sdk.exceptions import FatalAPIError
from hotglue_singer_sdk.streams import RESTStream

HOST = "https://app.amilia.com"
AUTH_URL = f"{HOST}/api/v3/authenticate"


class AmiliaAuthenticator(APIAuthenticatorBase):
    """Exchange Basic credentials for a Bearer token on first use.

    Discovery stays offline: the token request runs lazily when a stream
    first needs auth_headers.
    """

    def __init__(self, stream: RESTStream) -> None:
        super().__init__(stream)
        self.stream = stream
        self._token: str | None = None

    def _exchange_token(self) -> str:
        """Authenticate with Basic credentials and return the Amilia Token."""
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
        return token

    @property
    def auth_headers(self) -> dict:
        """Return Bearer authorization headers, fetching a token if needed."""
        if self._token is None:
            self._token = self._exchange_token()
        return {"Authorization": f"Bearer {self._token}"}


class AmiliaStream(RESTStream):
    """Full-table Amilia v3 stream with Items / Paging.Next pagination.

    All Amilia streams are FULL_TABLE: the API has no safe updated-since
    filters for incremental replication.
    """

    primary_keys: ClassVar[list[str]] = ["Id"]
    replication_key = None
    records_jsonpath = "$.Items[*]"
    next_page_token_jsonpath = "$.Paging.Next"

    @property
    def url_base(self) -> str:
        """Return the org-scoped Amilia v3 API root."""
        language = self.config.get("language", "en")
        org = self.config["org_identifier"]
        return f"{HOST}/api/v3/{language}/org/{org}"

    @cached_property
    def authenticator(self) -> AmiliaAuthenticator:
        """Return a Basic→Bearer authenticator for this stream."""
        return AmiliaAuthenticator(self)

    @property
    def http_headers(self) -> dict:
        """Return base HTTP headers for Amilia JSON requests."""
        return {"Accept": "application/json"}

    def get_url_params(
        self,
        context: dict | None,
        next_page_token: Any | None,
    ) -> dict[str, Any]:
        """Build page/perPage and stream filters; parse page from Paging.Next."""
        params: dict[str, Any] = {
            "perPage": self.config.get("per_page", 200),
            **self.get_filters(context),
        }
        if next_page_token:
            page = parse_qs(urlparse(str(next_page_token)).query).get("page", [None])[0]
            if page is not None:
                params["page"] = page
        else:
            params["page"] = 1
        return params

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Return stream-specific query filters applied on every page."""
        return {}
