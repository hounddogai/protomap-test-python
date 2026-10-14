"""Tiered incident notices: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredIncidentNoticeStatus(StrEnum):
    """Where a tiered incident notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredIncidentNotice:
    """A tiered incident notice. Its code is unique within a tenant."""

    code: str
    label: str
    window_days: int
    minimum: float
    duration_minutes: int
    updated_at: int
    expires_at: int
    currency: str
    tags: list[str]
    batch_size: int
    title: str
    status: TieredIncidentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIncidentNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredIncidentNoticeStatus) -> bool:
        match self.status:
            case TieredIncidentNoticeStatus.CREATED:
                return next_ == TieredIncidentNoticeStatus.PUBLISHED or next_ == TieredIncidentNoticeStatus.RETIRED
            case TieredIncidentNoticeStatus.VALIDATED:
                match next_:
                    case TieredIncidentNoticeStatus.PUBLISHED | TieredIncidentNoticeStatus.RETIRED:
                        return True
                return False
            case TieredIncidentNoticeStatus.PUBLISHED:
                match next_:
                    case TieredIncidentNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredIncidentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered incident notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.duration_minutes) * float(self.expires_at), 2)

    def copy(self) -> TieredIncidentNotice:
        return TieredIncidentNotice(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            currency=self.currency,
            tags=self.tags,
            batch_size=self.batch_size,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_incident_notice(code: str, label: str) -> TieredIncidentNotice:
    """Starts a tiered incident notice in status created."""
    return TieredIncidentNotice(
        code=code,
        label=label,
        window_days=0,
        minimum=0.0,
        duration_minutes=0,
        updated_at=0,
        expires_at=0,
        currency="",
        tags=[],
        batch_size=0,
        title="",
        status=TieredIncidentNoticeStatus.CREATED,
    )


class TieredIncidentNoticeRule(Protocol):
    """A rule a tiered incident notice must pass. Check returns its problems, or none."""

    def check(self, item: TieredIncidentNotice) -> list[str]: ...


@dataclass
class TieredIncidentNoticeRequiredTitleRule:
    message: str

    def check(self, item: TieredIncidentNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredIncidentNoticeMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredIncidentNotice) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class TieredIncidentNoticeCodePrefixRule:
    prefix: str

    def check(self, item: TieredIncidentNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredIncidentNoticeUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredIncidentNotice) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredIncidentNoticeRequiredCurrencyRule:
    message: str

    def check(self, item: TieredIncidentNotice) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredIncidentNoticeValidator:
    """Runs every rule of a tiered incident notice."""

    rules: list[TieredIncidentNoticeRule]

    def validate(self, item: TieredIncidentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredIncidentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIncidentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_incident_notice_validator() -> TieredIncidentNoticeValidator:
    return TieredIncidentNoticeValidator(
        rules=[TieredIncidentNoticeRequiredTitleRule(message="tiered incident notice needs a value"), TieredIncidentNoticeMinimumRangeRule(min=6.1, max=1767.1), TieredIncidentNoticeCodePrefixRule(prefix="REF"), TieredIncidentNoticeUpdatedAtRangeRule(min=120, max=86400), TieredIncidentNoticeRequiredCurrencyRule(message="tiered incident notice needs a value")],
    )


class TieredIncidentNoticeStore(Protocol):
    """Keeps tiered incident notices by code."""

    def find(self, code: str) -> TieredIncidentNotice | None: ...

    def save(self, item: TieredIncidentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredIncidentNotice]: ...


@dataclass
class MemoryTieredIncidentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredIncidentNotice]
    order: list[str]

    def find(self, code: str) -> TieredIncidentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredIncidentNotice) -> None:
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

    def list(self) -> list[TieredIncidentNotice]:
        out: list[TieredIncidentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_incident_notice_store() -> TieredIncidentNoticeStore:
    return MemoryTieredIncidentNoticeStore(items={}, order=[])


@dataclass
class CachedTieredIncidentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredIncidentNoticeStore
    entries: dict[str, TieredIncidentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredIncidentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredIncidentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredIncidentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredIncidentNotice]:
        return self.inner.list()


def new_cached_tiered_incident_notice_store(
    inner: MemoryTieredIncidentNoticeStore,
    ttl: int,
    clock: Clock,
) -> TieredIncidentNoticeStore:
    return CachedTieredIncidentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredIncidentNoticeQuery:
    """Selects tiered incident notices. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredIncidentNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredIncidentNotice]) -> list[TieredIncidentNotice]:
        matched: list[TieredIncidentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_incident_notices(
    store: TieredIncidentNoticeStore,
    query: TieredIncidentNoticeQuery,
) -> list[TieredIncidentNotice]:
    return query.apply(store.list())


class TieredIncidentNoticeModifier(Protocol):
    """One step of the tiered incident notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredIncidentNotice, value: float) -> float: ...


@dataclass
class MinimumTieredIncidentNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredIncidentNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelTieredIncidentNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredIncidentNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredIncidentNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredIncidentNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIncidentNoticeEngine:
    """Runs the tiered incident notice steps in order and keeps a trace of each."""

    steps: list[TieredIncidentNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredIncidentNotice) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredIncidentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_incident_notice_engine() -> TieredIncidentNoticeEngine:
    return TieredIncidentNoticeEngine(
        steps=[MinimumTieredIncidentNoticeAdjuster(minimum=27.0), LabelTieredIncidentNoticeAdjuster(factors={"east": 0.96}), RoundingTieredIncidentNoticeAdjuster(step=0.5)],
        trace=[],
        floor=0.7,
        ceiling=66769.0,
    )


@dataclass
class TieredIncidentNoticeReport:
    """Totals of tiered incident notices by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tiered_incident_notice_report(
    title: str,
    items: list[TieredIncidentNotice],
    clock: Clock,
) -> TieredIncidentNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredIncidentNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_incident_notice(score: float) -> str:
    """Names the band a tiered incident notice score falls in."""
    if score < 52.9:
        return "elevated"
    if score < 93.4:
        return "medium"
    return "high"


def tiered_incident_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_incident_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_incident_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
