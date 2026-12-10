"""Amilia v3 streams: persons, memberships, journal entries, and ledger codes."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, ClassVar

from tap_amilia.client import AmiliaStream


def scalar(kind: str) -> dict:
    return {"type": [kind, "null"]}


def obj(**properties: dict) -> dict:
    return {"type": ["object", "null"], "properties": properties}


def array(items: dict) -> dict:
    return {"type": ["array", "null"], "items": items}


STRING = scalar("string")
INTEGER = scalar("integer")
NUMBER = scalar("number")
BOOLEAN = scalar("boolean")
REFERENCE = obj(Id=INTEGER, Name=STRING)
ID_REFERENCE = obj(Id=INTEGER)
LEDGER = obj(Id=INTEGER, Code=STRING, Title=STRING)
PERSON = obj(
    Id=INTEGER,
    FirstName=STRING,
    LastName=STRING,
    FullName=STRING,
    DateOfBirth=STRING,
    Email=STRING,
    Telephone=STRING,
    TelephoneMobile=STRING,
    TelephoneWork=STRING,
)
MEMBERSHIP_DETAILS = obj(
    AgeRestriction=obj(
        Age=obj(AgeMin=INTEGER, AgeMax=INTEGER, IsAgeInMonths=BOOLEAN),
        AgeRestrictionInDateOf=STRING,
    ),
    SkillsRestriction=obj(Skills=array(REFERENCE), SkillRestrictionType=STRING),
    GenderRestriction=array(STRING),
    MembersConfiguration=array(
        obj(
            Name=STRING,
            MinimumAge=INTEGER,
            MaximumAge=INTEGER,
            MaximumCapacity=INTEGER,
        )
    ),
    FixedDates=obj(EffectiveDate=STRING, ExpirationDate=STRING, SalesDate=STRING),
    FixedDuration=obj(
        Duration=INTEGER,
        RecurrenceUnitType=STRING,
        RenewInterval=INTEGER,
        RenewIntervalUnitType=STRING,
    ),
    Merchandise=array(REFERENCE),
    ReplacementStatus=STRING,
    ReplacementConstraints=array(REFERENCE),
)


class PersonsStream(AmiliaStream):
    """Organization persons (FULL_TABLE).

    Endpoint: GET /persons. Sends showArchived from config
    show_archived (default false). No date filter exists on this endpoint,
    so every sync re-reads the person list.
    """

    name = "persons"
    path = "/persons"

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Apply the configured showArchived filter on every page."""
        return {"showArchived": str(self.config.get("show_archived", False)).lower()}

    schema = obj(
        **PERSON["properties"],
        OrganizationId=INTEGER,
        AccountId=INTEGER,
        AccountOwnerId=INTEGER,
        AccountOwnerFirstName=STRING,
        AccountOwnerLastName=STRING,
        AccountOwnerFullName=STRING,
        AccountOwnerEmail=STRING,
        AccountOwnerTelephoneMobile=STRING,
        IsArchived=BOOLEAN,
        Contacts=array(obj(**PERSON["properties"], Relationship=STRING, Type=STRING)),
        Skills=array(obj(Id=INTEGER, Name=STRING, AwardedDate=STRING)),
        MedicalInformation=obj(
            Allergies=obj(
                **{
                    k: BOOLEAN
                    for k in (
                        "Nuts",
                        "Peanuts",
                        "Eggs",
                        "InsectSting",
                        "Seafood",
                    )
                }
            ),
            Sicknesses=obj(
                **{
                    k: BOOLEAN
                    for k in (
                        "Asthma",
                        "Incontinence",
                        "HearingDisorder",
                        "Diabete",
                        "Hyperactive",
                        "Epilepsy",
                        "VisualDisorder",
                        "MotorHandicap",
                        "BehaviorDisorder",
                    )
                }
            ),
            Reactions=STRING,
            MedicationDosage=STRING,
            MedicationFrequency=STRING,
            MedicationOther=STRING,
            OtherAllergy=STRING,
            OtherSickness=STRING,
            MedicalStatus=STRING,
            HasSickness=BOOLEAN,
            HasAllergy=BOOLEAN,
        ),
        JoinDate=STRING,
        PictureUrl=STRING,
        AccessPictureUrl=STRING,
        Memberships=array(obj(Id=INTEGER)),
        ExternalId=STRING,
        Friend=STRING,
        PickupPassword=STRING,
        Gender=STRING,
        Address=obj(
            Latitude=NUMBER,
            Longitude=NUMBER,
            Address1=STRING,
            Address2=STRING,
            City=STRING,
            Country=STRING,
            StateProvince=STRING,
            ZipPostalCode=STRING,
        ),
        TelephoneWorkExtension=STRING,
        IsChild=BOOLEAN,
    )


class MembershipsStream(AmiliaStream):
    """Membership definitions (FULL_TABLE), not individual purchases.

    Endpoint: GET /memberships. Sends showHidden from config
    show_hidden (default false) and always showActiveonly=false.
    No date filter exists on this endpoint.
    """

    name = "memberships"
    path = "/memberships"

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Apply showHidden from config; include inactive definitions."""
        return {
            "showHidden": str(self.config.get("show_hidden", False)).lower(),
            "showActiveonly": "false",
        }

    schema = obj(
        Id=INTEGER,
        OrganizationId=INTEGER,
        Name=STRING,
        Description=STRING,
        Price=NUMBER,
        Position=INTEGER,
        IsArchived=BOOLEAN,
        IsVisible=BOOLEAN,
        DateCreated=STRING,
        MembershipType=STRING,
        LedgerCode=REFERENCE,
        Tags=array(REFERENCE),
        NetworkTags=array(REFERENCE),
        IndividualMembership=MEMBERSHIP_DETAILS,
        CorporateMembership=MEMBERSHIP_DETAILS,
        MultiPersonMembership=MEMBERSHIP_DETAILS,
    )


class MembershipsSoldStream(AmiliaStream):
    """Purchased memberships (FULL_TABLE) with person, level, state, and expiration.

    Endpoint: GET /memberships/sold. Always sends from=start_date because
    Amilia defaults to the last 30 days when from is omitted. start_date
    is a purchase-history window, not a Singer bookmark—State /

    Renewals reuse sold Id with a different InvoiceItemId, so the
    primary key is composite.
    """

    name = "memberships_sold"
    path = "/memberships/sold"
    primary_keys: ClassVar[list[str]] = ["Id", "InvoiceItemId"]

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Bound purchase history with the configured start_date window."""
        return {"from": self.config["start_date"]}

    schema = obj(
        Id=INTEGER,
        MembershipId=INTEGER,
        InvoiceItemId=INTEGER,
        PurchasedDate=STRING,
        EffectiveDate=STRING,
        ExpirationDate=STRING,
        State=STRING,
        Membership=REFERENCE,
        Person=PERSON,
    )


class JournalEntriesStream(AmiliaStream):
    """Sub-ledger journal entries (INCREMENTAL on EffectiveDate).

    Endpoint: GET /JournalEntries with an inclusive from/to date window.
    Amilia schedules revenue recognition ahead of time, so to is capped at
    today (UTC) to keep future-dated entries out of the sync and the bookmark.
    Each run re-reads the day before the bookmark: entries for a day keep
    arriving until that day ends in the organization's time zone.

    EffectiveDate stays an ISO string with its UTC offset: its date part is the
    organization's accounting date, which a UTC timestamp would shift.
    """

    name = "journal_entries"
    path = "/JournalEntries"
    replication_key = "EffectiveDate"
    is_sorted = False

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Window the sync from the bookmark (or start_date) through today."""
        start_date = self.config["start_date"]
        bookmark = self.get_starting_replication_key_value(context) or start_date
        resume_date = date.fromisoformat(bookmark[:10]) - timedelta(days=1)
        return {
            "from": max(date.fromisoformat(start_date), resume_date).isoformat(),
            "to": datetime.now(timezone.utc).date().isoformat(),
        }

    schema = obj(
        Id=INTEGER,
        EffectiveDate=STRING,
        LedgerEntry=LEDGER,
        Amount=NUMBER,
        PostingType=STRING,
        InvoiceItem=ID_REFERENCE,
        Invoice=ID_REFERENCE,
        Payment=ID_REFERENCE,
        Account=ID_REFERENCE,
        IsCorrection=BOOLEAN,
        GroupType=STRING,
        Details=array(
            obj(
                Id=INTEGER,
                Amount=NUMBER,
                PostingType=STRING,
                RevenueLedger=LEDGER,
                DeferredRevenueLedger=LEDGER,
                ContraRevenueLedger=LEDGER,
                DeferredContraRevenueLedger=LEDGER,
                LiabilityLedger=LEDGER,
                InvoiceItem=ID_REFERENCE,
            )
        ),
    )


class LedgerCodesStream(AmiliaStream):
    """Active general-ledger codes (FULL_TABLE), the accounts journal entries post to.

    Endpoint: GET /Ledgercodes with showArchived=false.
    """

    name = "ledger_codes"
    path = "/Ledgercodes"

    def get_filters(self, context: dict | None) -> dict[str, Any]:
        """Exclude archived ledger codes."""
        return {"showArchived": "false"}

    schema = obj(
        Id=INTEGER,
        Code=STRING,
        Title=STRING,
        Description=STRING,
        LedgerType=STRING,
        IsArchived=BOOLEAN,
        IsSystemGenerated=BOOLEAN,
    )
