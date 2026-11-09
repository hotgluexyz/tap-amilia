"""Amilia v3 streams: persons, membership definitions, and sold memberships."""

from __future__ import annotations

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
