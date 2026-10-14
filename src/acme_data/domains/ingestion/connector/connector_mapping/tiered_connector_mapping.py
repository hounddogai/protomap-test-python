"""Tiered connector mappings: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.targets.connector_target import ConnectorTarget, connector_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredConnectorMappingStatus(StrEnum):
    """Where a tiered connector mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredConnectorMapping:
    """One tiered connector mapping, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    country: str
    notes: str
    score: float
    status: TieredConnectorMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorMappingStatus) -> bool:
        match self.status:
            case TieredConnectorMappingStatus.OPEN:
                match next_:
                    case TieredConnectorMappingStatus.IN_REVIEW:
                        return True
                return False
            case TieredConnectorMappingStatus.IN_REVIEW:
                return next_ == TieredConnectorMappingStatus.RESOLVED or next_ == TieredConnectorMappingStatus.REOPENED
            case TieredConnectorMappingStatus.RESOLVED:
                match next_:
                    case TieredConnectorMappingStatus.REOPENED | TieredConnectorMappingStatus.ARCHIVED:
                        return True
                return False
            case TieredConnectorMappingStatus.REOPENED:
                return next_ == TieredConnectorMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredConnectorMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> TieredConnectorMapping:
        return TieredConnectorMapping(
            code=self.code,
            title=self.title,
            description=self.description,
            country=self.country,
            notes=self.notes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_connector_mapping(code: str, title: str) -> TieredConnectorMapping:
    """Starts a tiered connector mapping in status open."""
    return TieredConnectorMapping(
        code=code,
        title=title,
        description="",
        country="",
        notes="",
        score=0.0,
        status=TieredConnectorMappingStatus.OPEN,
    )


class TieredConnectorMappingRule(Protocol):
    """A rule a tiered connector mapping must pass. Check returns its problems, or none."""

    def check(self, item: TieredConnectorMapping) -> list[str]: ...


@dataclass
class TieredConnectorMappingCodePrefixRule:
    prefix: str

    def check(self, item: TieredConnectorMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredConnectorMappingCodeLengthRule:
    max_length: int

    def check(self, item: TieredConnectorMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorMappingCountryLengthRule:
    max_length: int

    def check(self, item: TieredConnectorMapping) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorMappingValidator:
    """Runs every rule of a tiered connector mapping."""

    rules: list[TieredConnectorMappingRule]

    def validate(self, item: TieredConnectorMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConnectorMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConnectorMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_connector_mapping_validator() -> TieredConnectorMappingValidator:
    return TieredConnectorMappingValidator(
        rules=[TieredConnectorMappingCodePrefixRule(prefix="X"), TieredConnectorMappingCodeLengthRule(max_length=3600), TieredConnectorMappingCountryLengthRule(max_length=3600)],
    )


class TieredConnectorMappingStore(Protocol):
    """Keeps tiered connector mappings by code."""

    def find(self, code: str) -> TieredConnectorMapping | None: ...

    def save(self, item: TieredConnectorMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorMapping]: ...


@dataclass
class MemoryTieredConnectorMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorMapping]
    order: list[str]

    def find(self, code: str) -> TieredConnectorMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorMapping) -> None:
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

    def list(self) -> list[TieredConnectorMapping]:
        out: list[TieredConnectorMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_mapping_store() -> TieredConnectorMappingStore:
    return MemoryTieredConnectorMappingStore(items={}, order=[])


@dataclass
class CachedTieredConnectorMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorMappingStore
    entries: dict[str, TieredConnectorMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorMapping]:
        return self.inner.list()


def new_cached_tiered_connector_mapping_store(
    inner: MemoryTieredConnectorMappingStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorMappingStore:
    return CachedTieredConnectorMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorMappingQuery:
    """Selects tiered connector mappings. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorMapping]) -> list[TieredConnectorMapping]:
        matched: list[TieredConnectorMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_mappings(
    store: TieredConnectorMappingStore,
    query: TieredConnectorMappingQuery,
) -> list[TieredConnectorMapping]:
    return query.apply(store.list())


class TieredConnectorMappingStep(Protocol):
    """One step of the tiered connector mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConnectorMapping, value: float) -> float: ...


@dataclass
class TieredConnectorMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingTieredConnectorMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredConnectorMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredConnectorMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryTieredConnectorMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredConnectorMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredConnectorMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConnectorMappingEngine:
    """Runs the tiered connector mapping steps in order and keeps a trace of each."""

    steps: list[TieredConnectorMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredConnectorMapping) -> float:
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

    def evaluate_all(self, items: list[TieredConnectorMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_connector_mapping_engine() -> TieredConnectorMappingEngine:
    return TieredConnectorMappingEngine(
        steps=[TieredConnectorMappingScoreOffsetAdjuster(weight=0.48), RoundingTieredConnectorMappingAdjuster(step=5.0), MinimumTieredConnectorMappingAdjuster(minimum=19.5), PercentTieredConnectorMappingAdjuster(percent=-7.4), CountryTieredConnectorMappingAdjuster(factors={"north": 0.72, "central": 1.25, "west": 1.09}), CapTieredConnectorMappingAdjuster(cap=48535.0)],
        trace=[],
        floor=0.3,
        ceiling=46344.1,
    )


@dataclass
class TieredConnectorMappingView:
    """How screens and exports show a tiered connector mapping."""

    code_text: str
    title: str
    description: str
    country: str
    notes: str
    score_text: str
    status_label: str


def to_tiered_connector_mapping_view(item: TieredConnectorMapping) -> TieredConnectorMappingView:
    return TieredConnectorMappingView(
        code_text=item.code,
        title=item.title,
        description=item.description,
        country=item.country,
        notes=truncate(item.notes, 40),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_connector_mapping_views(items: list[TieredConnectorMapping]) -> list[TieredConnectorMappingView]:
    views: list[TieredConnectorMappingView] = []
    for item in items:
        views.append(to_tiered_connector_mapping_view(item))
    return views


def sum_tiered_connector_mapping_view(view: TieredConnectorMappingView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class TieredConnectorMappingReport:
    """Totals of tiered connector mappings by country."""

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


def build_tiered_connector_mapping_report(
    title: str,
    items: list[TieredConnectorMapping],
    clock: Clock,
) -> TieredConnectorMappingReport:
    groups: dict[str, list[TieredConnectorMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConnectorMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredConnectorMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_connector_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def tiered_connector_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_connector_mapping(score: float) -> str:
    """Names the band a tiered connector mapping score falls in."""
    if score < 9.1:
        return "critical"
    if score < 36.2:
        return "elevated"
    if score < 50.8:
        return "ok"
    if score < 72.9:
        return "medium"
    return "minimal"


def summarize_connector_targets_for_mapping(items: list[ConnectorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_tiered_connector_mappings_from_target(items: list[ConnectorTarget]) -> list[TieredConnectorMapping]:
    out: list[TieredConnectorMapping] = []
    for item in items:
        derived = new_tiered_connector_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_tiered_connector_mapping(item: TieredConnectorMapping) -> str:
    return connector_target_bucket(item.measured_value())
