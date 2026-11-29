"""Resolved caller identity — kind-tagged (DESIGN.md §5.5/§6).

``kind`` drives surface assertions (oauth rejected on /admin/*, /oauth/authorize,
key management); ``(kind, subject)`` is the task identity-binding key (§5.1).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

CLAIM_MAX_ENTRIES = 256
CLAIM_MAX_VALUE = 256
# Whole claim set as JSON (non-ASCII counts 6 bytes a char). Two sets plus the
# rest of a refresh row stay under the ~32K-char Azure Table string limit.
CLAIM_MAX_SERIALIZED = 8192


def _fits(values: frozenset[str]) -> frozenset[str] | None:
    return values if len(json.dumps(sorted(values))) <= CLAIM_MAX_SERIALIZED else None


def claim_set(raw: Any) -> frozenset[str] | None:
    """Stored copy of a role/group claim: a list of str, or None (unknown).

    Non-str entries and values over 256 chars are dropped (never cut short); a
    non-list, a list over 256 entries or a set over 8 KiB as JSON is None (fail
    closed). Sign-in checks read the raw list and never use this."""
    if not isinstance(raw, list) or len(raw) > CLAIM_MAX_ENTRIES:
        return None
    return _fits(frozenset(v for v in raw if isinstance(v, str) and 0 < len(v) <= CLAIM_MAX_VALUE))


def stored_claim_set(raw: Any) -> frozenset[str] | None:
    """Read a persisted roles/groups field fail-closed: any malformed shape is
    None, never a partial set."""
    if not isinstance(raw, (list, tuple, set, frozenset)) or len(raw) > CLAIM_MAX_ENTRIES:
        return None
    if any(not isinstance(v, str) or len(v) > CLAIM_MAX_VALUE for v in raw):
        return None
    return _fits(frozenset(raw))


@dataclass(frozen=True, slots=True)
class Identity:
    kind: str  # "api_key" | "oauth" | "bootstrap"
    subject: str  # key id / token subject
    admin: bool = False
    label: str | None = None
    # Signed-in end user behind an OAuth client (GH-152); None keeps every key
    # byte-identical to a userless identity.
    user: str | None = None
    # Non-admin automation key (GH-182): passes require_identity even with
    # idp_disable_api_keys; never passes require_admin. Trailing so positional
    # callers keep working.
    service: bool = False
    # IdP roles/groups from sign-in (GH-288). None = unknown / not signed in;
    # empty = claim present and empty. repr=False keeps values out of logs.
    roles: frozenset[str] | None = field(default=None, repr=False)
    groups: frozenset[str] | None = field(default=None, repr=False)

    @property
    def binding(self) -> tuple[str, str]:
        if self.user is None:
            return (self.kind, self.subject)
        return (self.kind, f"{self.subject}|{self.user}")

    @property
    def principal_key(self) -> str:
        kind, subject = self.binding
        return f"{kind}:{subject}"
