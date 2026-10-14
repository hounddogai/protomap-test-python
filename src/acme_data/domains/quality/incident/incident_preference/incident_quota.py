"""Incident quotas: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.manifests.fallback_rule_set_threshold import (
    normalize_fallback_rule_set_threshold_code,
)
from acme_data.domains.quality.rule_set.manifests.primary_rule_set_bundle import PrimaryRuleSetBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentQuotaStatus(StrEnum):
    """Where a incident quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentQuota:
    """A incident quota as the incident team keeps it."""

    code: str
    name: str
    description: str
    budget: float
    owner_team: str
    cost: float
    pinned: bool
    region: str
    status: IncidentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentQuotaStatus) -> bool:
        match self.status:
            case IncidentQuotaStatus.REQUESTED:
                match next_:
                    case IncidentQuotaStatus.GRANTED:
                        return True
                return False
            case IncidentQuotaStatus.GRANTED:
                return next_ == IncidentQuotaStatus.REVOKED or next_ == IncidentQuotaStatus.EXPIRED
            case IncidentQuotaStatus.REVOKED:
                match next_:
                    case IncidentQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.cost + self.budget, 2)

    def copy(self) -> IncidentQuota:
        return IncidentQuota(
            code=self.code,
            name=self.name,
            description=self.description,
            budget=self.budget,
            owner_team=self.owner_team,
            cost=self.cost,
            pinned=self.pinned,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_incident_quota(code: str, name: str) -> IncidentQuota:
    """Starts a incident quota in status requested."""
    return IncidentQuota(
        code=code,
        name=name,
        description="",
        budget=0.0,
        owner_team="",
        cost=0.0,
        pinned=False,
        region="",
        status=IncidentQuotaStatus.REQUESTED,
    )


class IncidentQuotaRule(Protocol):
    """A rule a incident quota must pass. Check returns its problems, or none."""

    def check(self, item: IncidentQuota) -> list[str]: ...


@dataclass
class IncidentQuotaDescriptionLengthRule:
    max_length: int

    def check(self, item: IncidentQuota) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentQuotaNameLengthRule:
    max_length: int

    def check(self, item: IncidentQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentQuotaRequiredDescriptionRule:
    message: str

    def check(self, item: IncidentQuota) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentQuotaCodePrefixRule:
    prefix: str

    def check(self, item: IncidentQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentQuotaRequiredCodeRule:
    message: str

    def check(self, item: IncidentQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentQuotaOwnerTeamLengthRule:
    max_length: int

    def check(self, item: IncidentQuota) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentQuotaValidator:
    """Runs every rule of a incident quota."""

    rules: list[IncidentQuotaRule]

    def validate(self, item: IncidentQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_quota_validator() -> IncidentQuotaValidator:
    return IncidentQuotaValidator(
        rules=[IncidentQuotaDescriptionLengthRule(max_length=255), IncidentQuotaNameLengthRule(max_length=1000), IncidentQuotaRequiredDescriptionRule(message="incident quota needs a value"), IncidentQuotaCodePrefixRule(prefix="X"), IncidentQuotaRequiredCodeRule(message="incident quota needs an entry"), IncidentQuotaOwnerTeamLengthRule(max_length=120)],
    )


class IncidentQuotaStore(Protocol):
    """Keeps incident quotas by code."""

    def find(self, code: str) -> IncidentQuota | None: ...

    def save(self, item: IncidentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentQuota]: ...


@dataclass
class MemoryIncidentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentQuota]
    order: list[str]

    def find(self, code: str) -> IncidentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentQuota) -> None:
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

    def list(self) -> list[IncidentQuota]:
        out: list[IncidentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_quota_store() -> IncidentQuotaStore:
    return MemoryIncidentQuotaStore(items={}, order=[])


@dataclass
class CachedIncidentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentQuotaStore
    entries: dict[str, IncidentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentQuota]:
        return self.inner.list()


def new_cached_incident_quota_store(inner: MemoryIncidentQuotaStore, ttl: int, clock: Clock) -> IncidentQuotaStore:
    return CachedIncidentQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentQuotaQuery:
    """Selects incident quotas. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentQuota]) -> list[IncidentQuota]:
        matched: list[IncidentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_quotas(store: IncidentQuotaStore, query: IncidentQuotaQuery) -> list[IncidentQuota]:
    return query.apply(store.list())


@dataclass
class IncidentQuotaReport:
    """Totals of incident quotas by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_incident_quota_report(title: str, items: list[IncidentQuota], clock: Clock) -> IncidentQuotaReport:
    groups: dict[str, list[IncidentQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return IncidentQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentQuotaManager:
    """Moves incident quotas through their life cycle and keeps a journal of what it did."""

    store: IncidentQuotaStore
    validator: IncidentQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_quota_manager(store: IncidentQuotaStore, clock: Clock) -> IncidentQuotaManager:
    return IncidentQuotaManager(store=store, validator=default_incident_quota_validator(), clock=clock, journal=[])


def classify_incident_quota(score: float) -> str:
    """Names the band a incident quota score falls in."""
    if score < 65.6:
        return "critical"
    if score < 94.3:
        return "minimal"
    if score < 98.5:
        return "medium"
    return "elevated"


def normalize_incident_quota_code(code: str) -> str:
    """Puts a incident quota code in its canonical IQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IQ-"):
        return clean
    return f"IQ-{clean.replace(' ', '-')}"


def incident_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3544.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3544.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_incident_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_rule_set_bundles_for_quota(items: list[PrimaryRuleSetBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_incident_quotas_from_bundle(items: list[PrimaryRuleSetBundle]) -> list[IncidentQuota]:
    out: list[IncidentQuota] = []
    for item in items:
        derived = new_incident_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_incident_quota(item: IncidentQuota) -> str:
    return normalize_fallback_rule_set_threshold_code(item.code)
