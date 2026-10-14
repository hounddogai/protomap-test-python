"""Primary quarantine rules: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_audit.default_quarantine_audit import (
    DefaultQuarantineAudit,
    normalize_default_quarantine_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQuarantineRuleStatus(StrEnum):
    """Where a primary quarantine rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryQuarantineRule:
    """The record of a primary quarantine rule and its current status."""

    code: str
    name: str
    title: str
    model_id: str
    quantity: int
    timezone: str
    margin: float
    label: str
    locale: str
    status: PrimaryQuarantineRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQuarantineRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQuarantineRuleStatus) -> bool:
        match self.status:
            case PrimaryQuarantineRuleStatus.OPEN:
                match next_:
                    case PrimaryQuarantineRuleStatus.ARCHIVED:
                        return True
                return False
            case PrimaryQuarantineRuleStatus.IN_REVIEW:
                return next_ == PrimaryQuarantineRuleStatus.RESOLVED
            case PrimaryQuarantineRuleStatus.RESOLVED:
                return next_ == PrimaryQuarantineRuleStatus.REOPENED or next_ == PrimaryQuarantineRuleStatus.ARCHIVED
            case PrimaryQuarantineRuleStatus.REOPENED:
                match next_:
                    case PrimaryQuarantineRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQuarantineRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary quarantine rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.margin + float(self.quantity), 2)

    def copy(self) -> PrimaryQuarantineRule:
        return PrimaryQuarantineRule(
            code=self.code,
            name=self.name,
            title=self.title,
            model_id=self.model_id,
            quantity=self.quantity,
            timezone=self.timezone,
            margin=self.margin,
            label=self.label,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_quarantine_rule(code: str, name: str) -> PrimaryQuarantineRule:
    """Starts a primary quarantine rule in status open."""
    return PrimaryQuarantineRule(
        code=code,
        name=name,
        title="",
        model_id="",
        quantity=0,
        timezone="",
        margin=0.0,
        label="",
        locale="",
        status=PrimaryQuarantineRuleStatus.OPEN,
    )


class PrimaryQuarantineRuleRule(Protocol):
    """A rule a primary quarantine rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQuarantineRule) -> list[str]: ...


@dataclass
class PrimaryQuarantineRuleMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQuarantineRule) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQuarantineRuleModelIdLengthRule:
    max_length: int

    def check(self, item: PrimaryQuarantineRule) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQuarantineRuleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQuarantineRule) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQuarantineRuleValidator:
    """Runs every rule of a primary quarantine rule."""

    rules: list[PrimaryQuarantineRuleRule]

    def validate(self, item: PrimaryQuarantineRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryQuarantineRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQuarantineRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_quarantine_rule_validator() -> PrimaryQuarantineRuleValidator:
    return PrimaryQuarantineRuleValidator(
        rules=[PrimaryQuarantineRuleMarginRangeRule(min=3.2, max=1791.9), PrimaryQuarantineRuleModelIdLengthRule(max_length=120), PrimaryQuarantineRuleQuantityRangeRule(min=80, max=3600)],
    )


class PrimaryQuarantineRuleStore(Protocol):
    """Keeps primary quarantine rules by code."""

    def find(self, code: str) -> PrimaryQuarantineRule | None: ...

    def save(self, item: PrimaryQuarantineRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQuarantineRule]: ...


@dataclass
class MemoryPrimaryQuarantineRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQuarantineRule]
    order: list[str]

    def find(self, code: str) -> PrimaryQuarantineRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQuarantineRule) -> None:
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

    def list(self) -> list[PrimaryQuarantineRule]:
        out: list[PrimaryQuarantineRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_quarantine_rule_store() -> PrimaryQuarantineRuleStore:
    return MemoryPrimaryQuarantineRuleStore(items={}, order=[])


@dataclass
class CachedPrimaryQuarantineRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQuarantineRuleStore
    entries: dict[str, PrimaryQuarantineRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQuarantineRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQuarantineRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQuarantineRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQuarantineRule]:
        return self.inner.list()


def new_cached_primary_quarantine_rule_store(
    inner: MemoryPrimaryQuarantineRuleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQuarantineRuleStore:
    return CachedPrimaryQuarantineRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQuarantineRuleQuery:
    """Selects primary quarantine rules. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQuarantineRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQuarantineRule]) -> list[PrimaryQuarantineRule]:
        matched: list[PrimaryQuarantineRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_quarantine_rules(
    store: PrimaryQuarantineRuleStore,
    query: PrimaryQuarantineRuleQuery,
) -> list[PrimaryQuarantineRule]:
    return query.apply(store.list())


@dataclass
class PrimaryQuarantineRuleReport:
    """Totals of primary quarantine rules by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_primary_quarantine_rule_report(
    title: str,
    items: list[PrimaryQuarantineRule],
    clock: Clock,
) -> PrimaryQuarantineRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQuarantineRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_quarantine_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_primary_quarantine_rule(score: float) -> str:
    """Names the band a primary quarantine rule score falls in."""
    if score < 30.6:
        return "low"
    if score < 52.4:
        return "minimal"
    if score < 84.4:
        return "elevated"
    if score < 90.2:
        return "critical"
    return "ok"


def summarize_default_quarantine_audits_for_rule(items: list[DefaultQuarantineAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_quarantine_rules_from_audit(items: list[DefaultQuarantineAudit]) -> list[PrimaryQuarantineRule]:
    out: list[PrimaryQuarantineRule] = []
    for item in items:
        derived = new_primary_quarantine_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_primary_quarantine_rule(item: PrimaryQuarantineRule) -> str:
    return normalize_default_quarantine_audit_code(item.code)
