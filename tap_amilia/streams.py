"""Stream endpoints and explicit, nullable schemas for Amilia v3."""

from typing import ClassVar

from tap_amilia.client import AmiliaStream


def scalar(kind):
    return {"type": [kind, "null"]}


def obj(**properties):
    return {"type": ["object", "null"], "properties": properties}


def array(items):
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
    """Organization persons, with account links and membership definition IDs."""

    name = "persons"
    path = "/persons"

    def get_url_params(self, context, next_page_token):
        return {"showArchived": "true"}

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
    """Membership definitions, not individual purchases."""

    name = "memberships"
    path = "/memberships"

    def get_url_params(self, context, next_page_token):
        return {"showHidden": "true", "showActiveonly": "false"}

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
    """Purchased memberships with person, definition, state and expiration."""

    name = "memberships_sold"
    path = "/memberships/sold"
    # Renewals share Id; the invoice item identifies each purchase occurrence.
    primary_keys: ClassVar[list[str]] = ["Id", "InvoiceItemId"]

    def get_url_params(self, context, next_page_token):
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
