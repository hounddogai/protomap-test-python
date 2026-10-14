"""Rolling chargeback entries: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.lenient_cost_claim.fallback_query_cost_claim import (
    FallbackQueryCostClaim,
    fallback_query_cost_claim_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RollingChargebackEntryStatus(StrEnum):
    """Where a rolling chargeback entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingChargebackEntry:
    """A rolling chargeback entry. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    attempts: int
    floor_value: float
    visible: bool
    owner_team: str
    freshness_hours: int
    external_ref: str
    starts_at: int
    status: RollingChargebackEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingChargebackEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingChargebackEntryStatus) -> bool:
        match self.status:
            case RollingChargebackEntryStatus.REQUESTED:
                match next_:
                    case RollingChargebackEntryStatus.GRANTED | RollingChargebackEntryStatus.REVOKED:
                        return True
                return False
            case RollingChargebackEntryStatus.GRANTED:
                return next_ == RollingChargebackEntryStatus.REVOKED or next_ == RollingChargebackEntryStatus.EXPIRED
            case RollingChargebackEntryStatus.REVOKED:
                match next_:
                    case RollingChargebackEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingChargebackEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling chargeback entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.floor_value + float(self.attempts), 2)

    def copy(self) -> RollingChargebackEntry:
        return RollingChargebackEntry(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            attempts=self.attempts,
            floor_value=self.floor_value,
            visible=self.visible,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            external_ref=self.external_ref,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_chargeback_entry(code: str, label: str) -> RollingChargebackEntry:
    """Starts a rolling chargeback entry in status requested."""
    return RollingChargebackEntry(
        code=code,
        label=label,
        grace_days=0,
        attempts=0,
        floor_value=0.0,
        visible=False,
        owner_team="",
        freshness_hours=0,
        external_ref="",
        starts_at=0,
        status=RollingChargebackEntryStatus.REQUESTED,
    )


class RollingChargebackEntryRule(Protocol):
    """A rule a rolling chargeback entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingChargebackEntry) -> list[str]: ...


@dataclass
class RollingChargebackEntryExternalRefLengthRule:
    max_length: int

    def check(self, item: RollingChargebackEntry) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingChargebackEntryOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingChargebackEntry) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingChargebackEntryRequiredLabelRule:
    message: str

    def check(self, item: RollingChargebackEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingChargebackEntryValidator:
    """Runs every rule of a rolling chargeback entry."""

    rules: list[RollingChargebackEntryRule]

    def validate(self, item: RollingChargebackEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingChargebackEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingChargebackEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_chargeback_entry_validator() -> RollingChargebackEntryValidator:
    return RollingChargebackEntryValidator(
        rules=[RollingChargebackEntryExternalRefLengthRule(max_length=1000), RollingChargebackEntryOwnerTeamLengthRule(max_length=3600), RollingChargebackEntryRequiredLabelRule(message="rolling chargeback entry needs an entry")],
    )


class RollingChargebackEntryStore(Protocol):
    """Keeps rolling chargeback entries by code."""

    def find(self, code: str) -> RollingChargebackEntry | None: ...

    def save(self, item: RollingChargebackEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingChargebackEntry]: ...


@dataclass
class MemoryRollingChargebackEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingChargebackEntry]
    order: list[str]

    def find(self, code: str) -> RollingChargebackEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingChargebackEntry) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RollingChargebackEntry]:
        out: list[RollingChargebackEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_chargeback_entry_store() -> RollingChargebackEntryStore:
    return MemoryRollingChargebackEntryStore(items={}, order=[])


@dataclass
class CachedRollingChargebackEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingChargebackEntryStore
    entries: dict[str, RollingChargebackEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingChargebackEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingChargebackEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingChargebackEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingChargebackEntry]:
        return self.inner.list()


def new_cached_rolling_chargeback_entry_store(
    inner: MemoryRollingChargebackEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingChargebackEntryStore:
    return CachedRollingChargebackEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingChargebackEntryQuery:
    """Selects rolling chargeback entries. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingChargebackEntry) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingChargebackEntry]) -> list[RollingChargebackEntry]:
        matched: list[RollingChargebackEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_chargeback_entries(
    store: RollingChargebackEntryStore,
    query: RollingChargebackEntryQuery,
) -> list[RollingChargebackEntry]:
    return query.apply(store.list())


@dataclass
class RollingChargebackEntryView:
    """How screens and exports show a rolling chargeback entry."""

    code: str
    label: str
    grace_days: str
    attempts: str
    floor_value: str
    visible_text: str
    owner_team: str
    freshness_hours: str
    external_ref_text: str
    starts_at: str
    status_label: str


def to_rolling_chargeback_entry_view(item: RollingChargebackEntry) -> RollingChargebackEntryView:
    return RollingChargebackEntryView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 64),
        grace_days=str(item.grace_days),
        attempts=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        visible_text=f"{item.visible}",
        owner_team=truncate(item.owner_team, 40),
        freshness_hours=str(item.freshness_hours),
        external_ref_text=item.external_ref,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_chargeback_entry_views(items: list[RollingChargebackEntry]) -> list[RollingChargebackEntryView]:
    views: list[RollingChargebackEntryView] = []
    for item in items:
        views.append(to_rolling_chargeback_entry_view(item))
    return views


def sum_rolling_chargeback_entry_view(view: RollingChargebackEntryView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_attempts = int(view.attempts)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_grace_days) + float(parsed_attempts) + parsed_floor_value


def merge_rolling_chargeback_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_chargeback_entry_code(code: str) -> str:
    """Puts a rolling chargeback entry code in its canonical RCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCE-"):
        return clean
    return f"RCE-{clean.replace(' ', '-')}"


def summarize_fallback_query_cost_claims_for_entry(items: list[FallbackQueryCostClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_rolling_chargeback_entries_from_claim(
    items: list[FallbackQueryCostClaim],
) -> list[RollingChargebackEntry]:
    out: list[RollingChargebackEntry] = []
    for item in items:
        derived = new_rolling_chargeback_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_rolling_chargeback_entry(item: RollingChargebackEntry) -> str:
    return fallback_query_cost_claim_bucket(item.projected_value())
