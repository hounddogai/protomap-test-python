"""Strict query plan mappings: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryPlanMappingStatus(StrEnum):
    """Where a strict query plan mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictQueryPlanMapping:
    """One strict query plan mapping, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    drift: float
    batch_size: int
    model_id: str
    ceiling: float
    priority: int
    status: StrictQueryPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryPlanMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryPlanMappingStatus) -> bool:
        match self.status:
            case StrictQueryPlanMappingStatus.NEW:
                match next_:
                    case StrictQueryPlanMappingStatus.RUNNING:
                        return True
                return False
            case StrictQueryPlanMappingStatus.QUEUED:
                match next_:
                    case StrictQueryPlanMappingStatus.RUNNING | StrictQueryPlanMappingStatus.FAILED:
                        return True
                return False
            case StrictQueryPlanMappingStatus.RUNNING:
                return next_ == StrictQueryPlanMappingStatus.DONE
            case StrictQueryPlanMappingStatus.DONE:
                return next_ == StrictQueryPlanMappingStatus.FAILED
        return False

    def move_to(self, next_: StrictQueryPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.ceiling - self.drift, 2)

    def copy(self) -> StrictQueryPlanMapping:
        return StrictQueryPlanMapping(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            drift=self.drift,
            batch_size=self.batch_size,
            model_id=self.model_id,
            ceiling=self.ceiling,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_query_plan_mapping(code: str, title: str) -> StrictQueryPlanMapping:
    """Starts a strict query plan mapping in status new."""
    return StrictQueryPlanMapping(
        code=code,
        title=title,
        row_count=0,
        drift=0.0,
        batch_size=0,
        model_id="",
        ceiling=0.0,
        priority=0,
        status=StrictQueryPlanMappingStatus.NEW,
    )


class StrictQueryPlanMappingRule(Protocol):
    """A rule a strict query plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryPlanMapping) -> list[str]: ...


@dataclass
class StrictQueryPlanMappingRowCountRangeRule:
    min: int
    max: int

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class StrictQueryPlanMappingDriftRangeRule:
    min: float
    max: float

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class StrictQueryPlanMappingTitleLengthRule:
    max_length: int

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryPlanMappingModelIdLengthRule:
    max_length: int

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryPlanMappingBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class StrictQueryPlanMappingRequiredModelIdRule:
    message: str

    def check(self, item: StrictQueryPlanMapping) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryPlanMappingValidator:
    """Runs every rule of a strict query plan mapping."""

    rules: list[StrictQueryPlanMappingRule]

    def validate(self, item: StrictQueryPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictQueryPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_plan_mapping_validator() -> StrictQueryPlanMappingValidator:
    return StrictQueryPlanMappingValidator(
        rules=[StrictQueryPlanMappingRowCountRangeRule(min=64, max=120), StrictQueryPlanMappingDriftRangeRule(min=3.9, max=2902.4), StrictQueryPlanMappingTitleLengthRule(max_length=3600), StrictQueryPlanMappingModelIdLengthRule(max_length=120), StrictQueryPlanMappingBatchSizeRangeRule(min=32, max=120), StrictQueryPlanMappingRequiredModelIdRule(message="strict query plan mapping needs an entry")],
    )


class StrictQueryPlanMappingStore(Protocol):
    """Keeps strict query plan mappings by code."""

    def find(self, code: str) -> StrictQueryPlanMapping | None: ...

    def save(self, item: StrictQueryPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQueryPlanMapping]: ...


@dataclass
class MemoryStrictQueryPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQueryPlanMapping]
    order: list[str]

    def find(self, code: str) -> StrictQueryPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQueryPlanMapping) -> None:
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

    def list(self) -> list[StrictQueryPlanMapping]:
        out: list[StrictQueryPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_query_plan_mapping_store() -> StrictQueryPlanMappingStore:
    return MemoryStrictQueryPlanMappingStore(items={}, order=[])


@dataclass
class CachedStrictQueryPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQueryPlanMappingStore
    entries: dict[str, StrictQueryPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQueryPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQueryPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQueryPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQueryPlanMapping]:
        return self.inner.list()


def new_cached_strict_query_plan_mapping_store(
    inner: MemoryStrictQueryPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> StrictQueryPlanMappingStore:
    return CachedStrictQueryPlanMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQueryPlanMappingQuery:
    """Selects strict query plan mappings. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQueryPlanMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQueryPlanMapping]) -> list[StrictQueryPlanMapping]:
        matched: list[StrictQueryPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_query_plan_mappings(
    store: StrictQueryPlanMappingStore,
    query: StrictQueryPlanMappingQuery,
) -> list[StrictQueryPlanMapping]:
    return query.apply(store.list())


class StrictQueryPlanMappingStep(Protocol):
    """One step of the strict query plan mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryPlanMapping, value: float) -> float: ...


@dataclass
class TieredStrictQueryPlanMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictQueryPlanMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictQueryPlanMappingDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StrictQueryPlanMapping, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TitleStrictQueryPlanMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictQueryPlanMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictQueryPlanMappingEngine:
    """Runs the strict query plan mapping steps in order and keeps a trace of each."""

    steps: list[StrictQueryPlanMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictQueryPlanMapping) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[StrictQueryPlanMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_query_plan_mapping_engine() -> StrictQueryPlanMappingEngine:
    return StrictQueryPlanMappingEngine(
        steps=[TieredStrictQueryPlanMappingAdjuster(bounds=[6493.0, 7657.0, 8898.0, 9166.0], rates=[1.19, 0.96, 1.0, 1.03]), StrictQueryPlanMappingDriftOffsetAdjuster(weight=1.93), TitleStrictQueryPlanMappingAdjuster(factors={"retail": 1.24})],
        trace=[],
        floor=0.6,
        ceiling=94996.3,
    )


@dataclass
class StrictQueryPlanMappingReport:
    """Totals of strict query plan mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_query_plan_mapping_report(
    title: str,
    items: list[StrictQueryPlanMapping],
    clock: Clock,
) -> StrictQueryPlanMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictQueryPlanMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_query_plan_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-query-plan-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_query_plan_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87476.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87476.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_query_plan_mapping(score: float) -> str:
    """Names the band a strict query plan mapping score falls in."""
    if score < 8.8:
        return "ok"
    if score < 57.2:
        return "low"
    return "watch"


def strict_query_plan_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
