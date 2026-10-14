"""Default access request audits: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.schedule.manual_masking_rule_review import (
    manual_masking_rule_review_bucket,
)
from acme_data.domains.governance.masking_rule.schedule.masking_rule_schedule import MaskingRuleSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultAccessRequestAuditStatus(StrEnum):
    """Where a default access request audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultAccessRequestAudit:
    """A default access request audit as the access request team keeps it."""

    code: str
    title: str
    country: str
    currency: str
    summary: str
    cost: float
    status: DefaultAccessRequestAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAccessRequestAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultAccessRequestAuditStatus) -> bool:
        match self.status:
            case DefaultAccessRequestAuditStatus.CREATED:
                return next_ == DefaultAccessRequestAuditStatus.VALIDATED or next_ == DefaultAccessRequestAuditStatus.RETIRED
            case DefaultAccessRequestAuditStatus.VALIDATED:
                return next_ == DefaultAccessRequestAuditStatus.PUBLISHED or next_ == DefaultAccessRequestAuditStatus.RETIRED
            case DefaultAccessRequestAuditStatus.PUBLISHED:
                match next_:
                    case DefaultAccessRequestAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultAccessRequestAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default access request audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> DefaultAccessRequestAudit:
        return DefaultAccessRequestAudit(
            code=self.code,
            title=self.title,
            country=self.country,
            currency=self.currency,
            summary=self.summary,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_access_request_audit(code: str, title: str) -> DefaultAccessRequestAudit:
    """Starts a default access request audit in status created."""
    return DefaultAccessRequestAudit(
        code=code,
        title=title,
        country="",
        currency="",
        summary="",
        cost=0.0,
        status=DefaultAccessRequestAuditStatus.CREATED,
    )


class DefaultAccessRequestAuditStore(Protocol):
    """Keeps default access request audits by code."""

    def find(self, code: str) -> DefaultAccessRequestAudit | None: ...

    def save(self, item: DefaultAccessRequestAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAccessRequestAudit]: ...


@dataclass
class MemoryDefaultAccessRequestAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAccessRequestAudit]
    order: list[str]

    def find(self, code: str) -> DefaultAccessRequestAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAccessRequestAudit) -> None:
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

    def list(self) -> list[DefaultAccessRequestAudit]:
        out: list[DefaultAccessRequestAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_access_request_audit_store() -> DefaultAccessRequestAuditStore:
    return MemoryDefaultAccessRequestAuditStore(items={}, order=[])


@dataclass
class CachedDefaultAccessRequestAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAccessRequestAuditStore
    entries: dict[str, DefaultAccessRequestAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAccessRequestAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAccessRequestAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAccessRequestAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAccessRequestAudit]:
        return self.inner.list()


def new_cached_default_access_request_audit_store(
    inner: MemoryDefaultAccessRequestAuditStore,
    ttl: int,
    clock: Clock,
) -> DefaultAccessRequestAuditStore:
    return CachedDefaultAccessRequestAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAccessRequestAuditQuery:
    """Selects default access request audits. Empty fields match all."""

    country: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAccessRequestAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAccessRequestAudit]) -> list[DefaultAccessRequestAudit]:
        matched: list[DefaultAccessRequestAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_access_request_audits(
    store: DefaultAccessRequestAuditStore,
    query: DefaultAccessRequestAuditQuery,
) -> list[DefaultAccessRequestAudit]:
    return query.apply(store.list())


class DefaultAccessRequestAuditStep(Protocol):
    """One step of the default access request audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAccessRequestAudit, value: float) -> float: ...


@dataclass
class PercentDefaultAccessRequestAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAccessRequestAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryDefaultAccessRequestAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DefaultAccessRequestAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultAccessRequestAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultAccessRequestAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultAccessRequestAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultAccessRequestAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultAccessRequestAuditEngine:
    """Runs the default access request audit steps in order and keeps a trace of each."""

    steps: list[DefaultAccessRequestAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultAccessRequestAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAccessRequestAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_access_request_audit_engine() -> DefaultAccessRequestAuditEngine:
    return DefaultAccessRequestAuditEngine(
        steps=[PercentDefaultAccessRequestAuditAdjuster(percent=18.0), CountryDefaultAccessRequestAuditAdjuster(factors={"north": 0.77, "south": 0.92}), MinimumDefaultAccessRequestAuditAdjuster(minimum=36.7), TieredDefaultAccessRequestAuditAdjuster(bounds=[2347.0, 5295.0, 8454.0], rates=[1.03, 1.06, 1.12])],
        trace=[],
        floor=5.0,
        ceiling=45895.5,
    )


@dataclass
class DefaultAccessRequestAuditView:
    """How screens and exports show a default access request audit."""

    code: str
    title: str
    country: str
    currency_text: str
    summary: str
    cost: str
    status_label: str


def to_default_access_request_audit_view(item: DefaultAccessRequestAudit) -> DefaultAccessRequestAuditView:
    return DefaultAccessRequestAuditView(
        code=item.code,
        title=item.title,
        country=truncate(item.country, 40),
        currency_text=item.currency,
        summary=item.summary,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_access_request_audit_views(
    items: list[DefaultAccessRequestAudit],
) -> list[DefaultAccessRequestAuditView]:
    views: list[DefaultAccessRequestAuditView] = []
    for item in items:
        views.append(to_default_access_request_audit_view(item))
    return views


def sum_default_access_request_audit_view(view: DefaultAccessRequestAuditView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class DefaultAccessRequestAuditReport:
    """Totals of default access request audits by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_default_access_request_audit_report(
    title: str,
    items: list[DefaultAccessRequestAudit],
    clock: Clock,
) -> DefaultAccessRequestAuditReport:
    groups: dict[str, list[DefaultAccessRequestAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultAccessRequestAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultAccessRequestAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_access_request_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2129.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2129.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_access_request_audit(score: float) -> str:
    """Names the band a default access request audit score falls in."""
    if score < 15.6:
        return "minimal"
    if score < 32.4:
        return "medium"
    if score < 48.7:
        return "high"
    if score < 55.1:
        return "elevated"
    return "critical"


def merge_default_access_request_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_access_request_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_masking_rule_schedules_for_audit(items: list[MaskingRuleSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_default_access_request_audits_from_schedule(
    items: list[MaskingRuleSchedule],
) -> list[DefaultAccessRequestAudit]:
    out: list[DefaultAccessRequestAudit] = []
    for item in items:
        derived = new_default_access_request_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_default_access_request_audit(item: DefaultAccessRequestAudit) -> str:
    return manual_masking_rule_review_bucket(item.measured_value())
