"""Amilia v3 Singer tap."""

from __future__ import annotations

from typing import ClassVar

from hotglue_singer_sdk import Stream, Tap
from hotglue_singer_sdk import typing as th

from tap_amilia.streams import (
    JournalEntriesStream,
    LedgerCodesStream,
    MembershipsSoldStream,
    MembershipsStream,
    PersonsStream,
)

STREAM_TYPES = [
    PersonsStream,
    MembershipsStream,
    MembershipsSoldStream,
    JournalEntriesStream,
    LedgerCodesStream,
]


class TapAmilia(Tap):
    """Extract Amilia persons, memberships, journal entries, and ledger codes.

    journal_entries is INCREMENTAL on EffectiveDate; all other streams are
    FULL_TABLE because their endpoints have no safe updated-since filters.
    """

    name = "tap-amilia"
    config_jsonschema: ClassVar[dict] = th.PropertiesList(
        th.Property(
            "username",
            th.CustomType({"type": "string", "minLength": 1}),
            required=True,
            description="Amilia API username",
        ),
        th.Property(
            "password",
            th.CustomType({"type": "string", "minLength": 1}),
            required=True,
            description="Amilia API password",
        ),
        th.Property(
            "org_identifier",
            th.CustomType({"type": "string", "pattern": "^[A-Za-z0-9_-]+$"}),
            required=True,
            description="Organization numeric ID or URL slug",
        ),
        th.Property(
            "language",
            th.CustomType({"type": "string", "enum": ["en", "fr"]}),
            default="en",
            description="API language for localizable values",
        ),
        th.Property(
            "per_page",
            th.CustomType({"type": "integer", "minimum": 5, "maximum": 500}),
            default=200,
            description="Page size for Amilia list endpoints",
        ),
        th.Property(
            "start_date",
            th.DateType,
            default="2000-01-01",
            description=(
                "Inclusive lower bound (YYYY-MM-DD) for memberships_sold purchase "
                "history and for the first journal_entries sync"
            ),
        ),
        th.Property(
            "show_archived",
            th.BooleanType,
            default=False,
            description="Include archived persons when syncing the persons stream",
        ),
        th.Property(
            "show_hidden",
            th.BooleanType,
            default=False,
            description="Include hidden membership definitions when syncing memberships",
        ),
    ).to_dict()

    def discover_streams(self) -> list[Stream]:
        """Return the Amilia streams for this tap."""
        return [stream_class(tap=self) for stream_class in STREAM_TYPES]


if __name__ == "__main__":
    TapAmilia.cli()
