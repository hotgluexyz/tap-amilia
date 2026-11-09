"""Amilia v3 Singer tap."""

from datetime import date
from typing import ClassVar

from hotglue_singer_sdk import Tap
from hotglue_singer_sdk.exceptions import ConfigValidationError

from tap_amilia.client import AmiliaAuthenticator
from tap_amilia.streams import MembershipsSoldStream, MembershipsStream, PersonsStream


class TapAmilia(Tap):
    """Extract persons, membership definitions and sold memberships."""

    name = "tap-amilia"
    config_jsonschema: ClassVar[dict] = {
        "type": "object",
        "required": ["username", "password", "org_identifier"],
        "properties": {
            "username": {"type": "string", "minLength": 1, "secret": True},
            "password": {"type": "string", "minLength": 1, "secret": True},
            "org_identifier": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"},
            "language": {"type": "string", "enum": ["en", "fr"], "default": "en"},
            "per_page": {"type": "integer", "minimum": 5, "maximum": 500, "default": 200},
            "start_date": {"type": "string", "format": "date", "default": "2000-01-01"},
        },
    }

    def _validate_config(self, raise_errors=True, warnings_as_errors=False):
        warnings, errors = super()._validate_config(raise_errors, warnings_as_errors)
        try:
            date.fromisoformat(self.config["start_date"])
        except (ValueError, TypeError):
            message = "start_date must be a valid YYYY-MM-DD calendar date"
            if raise_errors:
                raise ConfigValidationError(message) from None
            errors.append(message)
        return warnings, errors

    def discover_streams(self):
        streams = [cls(self) for cls in (PersonsStream, MembershipsStream, MembershipsSoldStream)]
        authenticator = AmiliaAuthenticator(streams[0])
        for stream in streams:
            stream._amilia_authenticator = authenticator
        return streams


if __name__ == "__main__":
    TapAmilia.cli()
