"""Audit policies: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditPolicyStatus(StrEnum):
    """Where a audit policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditPolicy:
    """One audit policy, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    attributes: dict[str, str]
    grace_days: int
    country: str
    status: AuditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditPolicyStatus) -> bool:
        match self.status:
            case AuditPolicyStatus.OPEN:
                return next_ == AuditPolicyStatus.ARCHIVED
            case AuditPolicyStatus.IN_REVIEW:
                match next_:
                    case AuditPolicyStatus.ARCHIVED:
                        return True
                return False
            case AuditPolicyStatus.RESOLVED:
                match next_:
                    case AuditPolicyStatus.REOPENED | AuditPolicyStatus.ARCHIVED:
                        return True
                return False
            case AuditPolicyStatus.REOPENED:
                return next_ == AuditPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: AuditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> AuditPolicy:
        return AuditPolicy(
            code=self.code,
            title=self.title,
            segment=self.segment,
            attributes=self.attributes,
            grace_days=self.grace_days,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_audit_policy(code: str, title: str) -> AuditPolicy:
    """Starts a audit policy in status open."""
    return AuditPolicy(
        code=code,
        title=title,
        segment="",
        attributes={},
        grace_days=0,
        country="",
        status=AuditPolicyStatus.OPEN,
    )


class AuditPolicyRule(Protocol):
    """A rule a audit policy must pass. Check returns its problems, or none."""

    def check(self, item: AuditPolicy) -> list[str]: ...


@dataclass
class AuditPolicyAllowedCountryRule:
    allowed: list[str]

    def check(self, item: AuditPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is duplicated"]
        return []


@dataclass
class AuditPolicyCodeLengthRule:
    max_length: int

    def check(self, item: AuditPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditPolicyCodePrefixRule:
    prefix: str

    def check(self, item: AuditPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditPolicyRequiredTitleRule:
    message: str

    def check(self, item: AuditPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditPolicyRequiredCodeRule:
    message: str

    def check(self, item: AuditPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditPolicyCountryLengthRule:
    max_length: int

    def check(self, item: AuditPolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditPolicyValidator:
    """Runs every rule of a audit policy."""

    rules: list[AuditPolicyRule]

    def validate(self, item: AuditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_policy_validator() -> AuditPolicyValidator:
    return AuditPolicyValidator(
        rules=[AuditPolicyAllowedCountryRule(allowed=[]), AuditPolicyCodeLengthRule(max_length=120), AuditPolicyCodePrefixRule(prefix="ACM"), AuditPolicyRequiredTitleRule(message="audit policy needs this field"), AuditPolicyRequiredCodeRule(message="audit policy needs this field"), AuditPolicyCountryLengthRule(max_length=32)],
    )


class AuditPolicyStore(Protocol):
    """Keeps audit policies by code."""

    def find(self, code: str) -> AuditPolicy | None: ...

    def save(self, item: AuditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditPolicy]: ...


@dataclass
class MemoryAuditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditPolicy]
    order: list[str]

    def find(self, code: str) -> AuditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditPolicy) -> None:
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

    def list(self) -> list[AuditPolicy]:
        out: list[AuditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_policy_store() -> AuditPolicyStore:
    return MemoryAuditPolicyStore(items={}, order=[])


@dataclass
class CachedAuditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditPolicyStore
    entries: dict[str, AuditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditPolicy]:
        return self.inner.list()


def new_cached_audit_policy_store(inner: MemoryAuditPolicyStore, ttl: int, clock: Clock) -> AuditPolicyStore:
    return CachedAuditPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditPolicyQuery:
    """Selects audit policies. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditPolicy]) -> list[AuditPolicy]:
        matched: list[AuditPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_policies(store: AuditPolicyStore, query: AuditPolicyQuery) -> list[AuditPolicy]:
    return query.apply(store.list())


@dataclass
class AuditPolicyView:
    """How screens and exports show a audit policy."""

    code_text: str
    title: str
    segment_text: str
    grace_days: str
    country: str
    status_label: str


def to_audit_policy_view(item: AuditPolicy) -> AuditPolicyView:
    return AuditPolicyView(
        code_text=item.code,
        title=item.title,
        segment_text=truncate(item.segment, 64),
        grace_days=str(item.grace_days),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_audit_policy_views(items: list[AuditPolicy]) -> list[AuditPolicyView]:
    views: list[AuditPolicyView] = []
    for item in items:
        views.append(to_audit_policy_view(item))
    return views


def sum_audit_policy_view(view: AuditPolicyView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class AuditPolicyReport:
    """Totals of audit policies by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_audit_policy_report(title: str, items: list[AuditPolicy], clock: Clock) -> AuditPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AuditPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10562.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10562.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_audit_policy(score: float) -> str:
    """Names the band a audit policy score falls in."""
    if score < 19.4:
        return "low"
    if score < 27.1:
        return "watch"
    if score < 41.4:
        return "elevated"
    if score < 73.3:
        return "critical"
    return "medium"


def audit_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
