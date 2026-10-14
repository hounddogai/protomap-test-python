"""Seasonal snapshot budgets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class SeasonalSnapshotBudgetStatus(StrEnum):
    """Where a seasonal snapshot budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalSnapshotBudget:
    """The record of a seasonal snapshot budget and its current status."""

    code: str
    label: str
    batch_size: int
    attempts: int
    score: float
    freshness_hours: int
    status: SeasonalSnapshotBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotBudgetStatus) -> bool:
        match self.status:
            case SeasonalSnapshotBudgetStatus.CREATED:
                match next_:
                    case SeasonalSnapshotBudgetStatus.VALIDATED | SeasonalSnapshotBudgetStatus.RETIRED:
                        return True
                return False
            case SeasonalSnapshotBudgetStatus.VALIDATED:
                match next_:
                    case SeasonalSnapshotBudgetStatus.RETIRED:
                        return True
                return False
            case SeasonalSnapshotBudgetStatus.PUBLISHED:
                match next_:
                    case SeasonalSnapshotBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSnapshotBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.score - float(self.batch_size), 2)

    def copy(self) -> SeasonalSnapshotBudget:
        return SeasonalSnapshotBudget(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            attempts=self.attempts,
            score=self.score,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_snapshot_budget(code: str, label: str) -> SeasonalSnapshotBudget:
    """Starts a seasonal snapshot budget in status created."""
    return SeasonalSnapshotBudget(
        code=code,
        label=label,
        batch_size=0,
        attempts=0,
        score=0.0,
        freshness_hours=0,
        status=SeasonalSnapshotBudgetStatus.CREATED,
    )


class SeasonalSnapshotBudgetRule(Protocol):
    """A rule a seasonal snapshot budget must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotBudget) -> list[str]: ...


@dataclass
class SeasonalSnapshotBudgetLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalSnapshotBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSnapshotBudgetBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalSnapshotBudget) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalSnapshotBudgetFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalSnapshotBudget) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalSnapshotBudgetCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSnapshotBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSnapshotBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalSnapshotBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class SeasonalSnapshotBudgetValidator:
    """Runs every rule of a seasonal snapshot budget."""

    rules: list[SeasonalSnapshotBudgetRule]

    def validate(self, item: SeasonalSnapshotBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSnapshotBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_budget_validator() -> SeasonalSnapshotBudgetValidator:
    return SeasonalSnapshotBudgetValidator(
        rules=[SeasonalSnapshotBudgetLabelLengthRule(max_length=1000), SeasonalSnapshotBudgetBatchSizeRangeRule(min=16, max=3600), SeasonalSnapshotBudgetFreshnessHoursRangeRule(min=80, max=255), SeasonalSnapshotBudgetCodePrefixRule(prefix="REF"), SeasonalSnapshotBudgetAllowedLabelRule(allowed=["lenient", "lenient"])],
    )


class SeasonalSnapshotBudgetStore(Protocol):
    """Keeps seasonal snapshot budgets by code."""

    def find(self, code: str) -> SeasonalSnapshotBudget | None: ...

    def save(self, item: SeasonalSnapshotBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotBudget]: ...


@dataclass
class MemorySeasonalSnapshotBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotBudget]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotBudget) -> None:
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

    def list(self) -> list[SeasonalSnapshotBudget]:
        out: list[SeasonalSnapshotBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_budget_store() -> SeasonalSnapshotBudgetStore:
    return MemorySeasonalSnapshotBudgetStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotBudgetStore
    entries: dict[str, SeasonalSnapshotBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotBudget]:
        return self.inner.list()


def new_cached_seasonal_snapshot_budget_store(
    inner: MemorySeasonalSnapshotBudgetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotBudgetStore:
    return CachedSeasonalSnapshotBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotBudgetQuery:
    """Selects seasonal snapshot budgets. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotBudget]) -> list[SeasonalSnapshotBudget]:
        matched: list[SeasonalSnapshotBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_budgets(
    store: SeasonalSnapshotBudgetStore,
    query: SeasonalSnapshotBudgetQuery,
) -> list[SeasonalSnapshotBudget]:
    return query.apply(store.list())


class SeasonalSnapshotBudgetStep(Protocol):
    """One step of the seasonal snapshot budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSnapshotBudget, value: float) -> float: ...


@dataclass
class LabelSeasonalSnapshotBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalSnapshotBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalSnapshotBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalSnapshotBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalSnapshotBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalSnapshotBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalSnapshotBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalSnapshotBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalSnapshotBudgetEngine:
    """Runs the seasonal snapshot budget steps in order and keeps a trace of each."""

    steps: list[SeasonalSnapshotBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalSnapshotBudget) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[SeasonalSnapshotBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_snapshot_budget_engine() -> SeasonalSnapshotBudgetEngine:
    return SeasonalSnapshotBudgetEngine(
        steps=[LabelSeasonalSnapshotBudgetAdjuster(factors={"west": 1.29, "retail": 1.06}), CapSeasonalSnapshotBudgetAdjuster(cap=27207.0), MinimumSeasonalSnapshotBudgetAdjuster(minimum=31.7), PercentSeasonalSnapshotBudgetAdjuster(percent=-17.3)],
        trace=[],
        floor=1.1,
        ceiling=43781.7,
    )


@dataclass
class SeasonalSnapshotBudgetView:
    """How screens and exports show a seasonal snapshot budget."""

    code: str
    label_text: str
    batch_size: str
    attempts: str
    score: str
    freshness_hours: str
    status_label: str


def to_seasonal_snapshot_budget_view(item: SeasonalSnapshotBudget) -> SeasonalSnapshotBudgetView:
    return SeasonalSnapshotBudgetView(
        code=item.code,
        label_text=item.label,
        batch_size=str(item.batch_size),
        attempts=str(item.attempts),
        score=format(item.score, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_snapshot_budget_views(items: list[SeasonalSnapshotBudget]) -> list[SeasonalSnapshotBudgetView]:
    views: list[SeasonalSnapshotBudgetView] = []
    for item in items:
        views.append(to_seasonal_snapshot_budget_view(item))
    return views


def sum_seasonal_snapshot_budget_view(view: SeasonalSnapshotBudgetView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score)
    return float(parsed_batch_size) + float(parsed_attempts) + parsed_score


def normalize_seasonal_snapshot_budget_code(code: str) -> str:
    """Puts a seasonal snapshot budget code in its canonical SSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSB-"):
        return clean
    return f"SSB-{clean.replace(' ', '-')}"


def seasonal_snapshot_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
