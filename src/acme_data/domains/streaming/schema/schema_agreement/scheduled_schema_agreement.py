"""Scheduled schema agreements: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSchemaAgreementStatus(StrEnum):
    """Where a scheduled schema agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledSchemaAgreement:
    """One scheduled schema agreement, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    reviewer: str
    pinned: bool
    window_days: int
    external_ref: str
    status: ScheduledSchemaAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchemaAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchemaAgreementStatus) -> bool:
        match self.status:
            case ScheduledSchemaAgreementStatus.OPEN:
                match next_:
                    case ScheduledSchemaAgreementStatus.IN_REVIEW | ScheduledSchemaAgreementStatus.REOPENED:
                        return True
                return False
            case ScheduledSchemaAgreementStatus.IN_REVIEW:
                match next_:
                    case ScheduledSchemaAgreementStatus.REOPENED | ScheduledSchemaAgreementStatus.ARCHIVED:
                        return True
                return False
            case ScheduledSchemaAgreementStatus.RESOLVED:
                match next_:
                    case ScheduledSchemaAgreementStatus.REOPENED | ScheduledSchemaAgreementStatus.ARCHIVED:
                        return True
                return False
            case ScheduledSchemaAgreementStatus.REOPENED:
                match next_:
                    case ScheduledSchemaAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSchemaAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schema agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ScheduledSchemaAgreement:
        return ScheduledSchemaAgreement(
            code=self.code,
            name=self.name,
            locale=self.locale,
            reviewer=self.reviewer,
            pinned=self.pinned,
            window_days=self.window_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_schema_agreement(code: str, name: str) -> ScheduledSchemaAgreement:
    """Starts a scheduled schema agreement in status open."""
    return ScheduledSchemaAgreement(
        code=code,
        name=name,
        locale="",
        reviewer="",
        pinned=False,
        window_days=0,
        external_ref="",
        status=ScheduledSchemaAgreementStatus.OPEN,
    )


class ScheduledSchemaAgreementStore(Protocol):
    """Keeps scheduled schema agreements by code."""

    def find(self, code: str) -> ScheduledSchemaAgreement | None: ...

    def save(self, item: ScheduledSchemaAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchemaAgreement]: ...


@dataclass
class MemoryScheduledSchemaAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchemaAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduledSchemaAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchemaAgreement) -> None:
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

    def list(self) -> list[ScheduledSchemaAgreement]:
        out: list[ScheduledSchemaAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schema_agreement_store() -> ScheduledSchemaAgreementStore:
    return MemoryScheduledSchemaAgreementStore(items={}, order=[])


@dataclass
class CachedScheduledSchemaAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchemaAgreementStore
    entries: dict[str, ScheduledSchemaAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchemaAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchemaAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchemaAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchemaAgreement]:
        return self.inner.list()


def new_cached_scheduled_schema_agreement_store(
    inner: MemoryScheduledSchemaAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchemaAgreementStore:
    return CachedScheduledSchemaAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchemaAgreementQuery:
    """Selects scheduled schema agreements. Empty fields match all."""

    locale: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchemaAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchemaAgreement]) -> list[ScheduledSchemaAgreement]:
        matched: list[ScheduledSchemaAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schema_agreements(
    store: ScheduledSchemaAgreementStore,
    query: ScheduledSchemaAgreementQuery,
) -> list[ScheduledSchemaAgreement]:
    return query.apply(store.list())


class ScheduledSchemaAgreementModifier(Protocol):
    """One step of the scheduled schema agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchemaAgreement, value: float) -> float: ...


@dataclass
class LocaleScheduledSchemaAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledSchemaAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledSchemaAgreementWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ScheduledSchemaAgreement, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PercentScheduledSchemaAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSchemaAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledSchemaAgreementEngine:
    """Runs the scheduled schema agreement steps in order and keeps a trace of each."""

    steps: list[ScheduledSchemaAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSchemaAgreement) -> float:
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

    def evaluate_all(self, items: list[ScheduledSchemaAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_schema_agreement_engine() -> ScheduledSchemaAgreementEngine:
    return ScheduledSchemaAgreementEngine(
        steps=[LocaleScheduledSchemaAgreementAdjuster(factors={"online": 0.81}), ScheduledSchemaAgreementWindowDaysOffsetAdjuster(weight=1.15), PercentScheduledSchemaAgreementAdjuster(percent=-14.0)],
        trace=[],
        floor=0.0,
        ceiling=26700.5,
    )


@dataclass
class ScheduledSchemaAgreementView:
    """How screens and exports show a scheduled schema agreement."""

    code: str
    name: str
    locale: str
    reviewer: str
    pinned_text: str
    window_days_text: str
    external_ref: str
    status_label: str


def to_scheduled_schema_agreement_view(item: ScheduledSchemaAgreement) -> ScheduledSchemaAgreementView:
    return ScheduledSchemaAgreementView(
        code=item.code,
        name=item.name,
        locale=item.locale,
        reviewer=item.reviewer,
        pinned_text=f"{item.pinned}",
        window_days_text=str(item.window_days),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schema_agreement_views(
    items: list[ScheduledSchemaAgreement],
) -> list[ScheduledSchemaAgreementView]:
    views: list[ScheduledSchemaAgreementView] = []
    for item in items:
        views.append(to_scheduled_schema_agreement_view(item))
    return views


def sum_scheduled_schema_agreement_view(view: ScheduledSchemaAgreementView) -> float:
    parsed_window_days = int(view.window_days_text)
    return float(parsed_window_days)


@dataclass
class ScheduledSchemaAgreementReport:
    """Totals of scheduled schema agreements by locale."""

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


def build_scheduled_schema_agreement_report(
    title: str,
    items: list[ScheduledSchemaAgreement],
    clock: Clock,
) -> ScheduledSchemaAgreementReport:
    groups: dict[str, list[ScheduledSchemaAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSchemaAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledSchemaAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_schema_agreement(score: float) -> str:
    """Names the band a scheduled schema agreement score falls in."""
    if score < 17.0:
        return "low"
    if score < 48.5:
        return "minimal"
    if score < 51.0:
        return "elevated"
    if score < 87.1:
        return "high"
    return "critical"


def scheduled_schema_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99795.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99795.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_schema_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-schema-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
