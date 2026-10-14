"""Tiered cell run estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredCellRunEstimateStatus(StrEnum):
    """Where a tiered cell run estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredCellRunEstimate:
    """The record of a tiered cell run estimate and its current status."""

    code: str
    title: str
    version: int
    timezone: str
    ends_at: int
    capacity: int
    owner_id: str
    status: TieredCellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCellRunEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredCellRunEstimateStatus) -> bool:
        match self.status:
            case TieredCellRunEstimateStatus.CREATED:
                return next_ == TieredCellRunEstimateStatus.PUBLISHED
            case TieredCellRunEstimateStatus.VALIDATED:
                match next_:
                    case TieredCellRunEstimateStatus.PUBLISHED | TieredCellRunEstimateStatus.RETIRED:
                        return True
                return False
            case TieredCellRunEstimateStatus.PUBLISHED:
                return next_ == TieredCellRunEstimateStatus.RETIRED
        return False

    def move_to(self, next_: TieredCellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) + float(self.capacity), 2)

    def copy(self) -> TieredCellRunEstimate:
        return TieredCellRunEstimate(
            code=self.code,
            title=self.title,
            version=self.version,
            timezone=self.timezone,
            ends_at=self.ends_at,
            capacity=self.capacity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_cell_run_estimate(code: str, title: str) -> TieredCellRunEstimate:
    """Starts a tiered cell run estimate in status created."""
    return TieredCellRunEstimate(
        code=code,
        title=title,
        version=0,
        timezone="",
        ends_at=0,
        capacity=0,
        owner_id="",
        status=TieredCellRunEstimateStatus.CREATED,
    )


class TieredCellRunEstimateRule(Protocol):
    """A rule a tiered cell run estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredCellRunEstimate) -> list[str]: ...


@dataclass
class TieredCellRunEstimateRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredCellRunEstimate) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCellRunEstimateCodePrefixRule:
    prefix: str

    def check(self, item: TieredCellRunEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredCellRunEstimateTimezoneLengthRule:
    max_length: int

    def check(self, item: TieredCellRunEstimate) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCellRunEstimateValidator:
    """Runs every rule of a tiered cell run estimate."""

    rules: list[TieredCellRunEstimateRule]

    def validate(self, item: TieredCellRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCellRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCellRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cell_run_estimate_validator() -> TieredCellRunEstimateValidator:
    return TieredCellRunEstimateValidator(
        rules=[TieredCellRunEstimateRequiredOwnerIdRule(message="tiered cell run estimate needs an entry"), TieredCellRunEstimateCodePrefixRule(prefix="REF"), TieredCellRunEstimateTimezoneLengthRule(max_length=1000)],
    )


class TieredCellRunEstimateStore(Protocol):
    """Keeps tiered cell run estimates by code."""

    def find(self, code: str) -> TieredCellRunEstimate | None: ...

    def save(self, item: TieredCellRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCellRunEstimate]: ...


@dataclass
class MemoryTieredCellRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCellRunEstimate]
    order: list[str]

    def find(self, code: str) -> TieredCellRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCellRunEstimate) -> None:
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

    def list(self) -> list[TieredCellRunEstimate]:
        out: list[TieredCellRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cell_run_estimate_store() -> TieredCellRunEstimateStore:
    return MemoryTieredCellRunEstimateStore(items={}, order=[])


@dataclass
class CachedTieredCellRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCellRunEstimateStore
    entries: dict[str, TieredCellRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCellRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCellRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCellRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCellRunEstimate]:
        return self.inner.list()


def new_cached_tiered_cell_run_estimate_store(
    inner: MemoryTieredCellRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredCellRunEstimateStore:
    return CachedTieredCellRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCellRunEstimateQuery:
    """Selects tiered cell run estimates. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCellRunEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCellRunEstimate]) -> list[TieredCellRunEstimate]:
        matched: list[TieredCellRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cell_run_estimates(
    store: TieredCellRunEstimateStore,
    query: TieredCellRunEstimateQuery,
) -> list[TieredCellRunEstimate]:
    return query.apply(store.list())


class TieredCellRunEstimateAdjuster(Protocol):
    """One step of the tiered cell run estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float: ...


@dataclass
class CapTieredCellRunEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredCellRunEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCellRunEstimateCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class PercentTieredCellRunEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredCellRunEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCellRunEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCellRunEstimateEngine:
    """Runs the tiered cell run estimate steps in order and keeps a trace of each."""

    steps: list[TieredCellRunEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCellRunEstimate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCellRunEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_cell_run_estimate_engine() -> TieredCellRunEstimateEngine:
    return TieredCellRunEstimateEngine(
        steps=[CapTieredCellRunEstimateAdjuster(cap=22244.0), MinimumTieredCellRunEstimateAdjuster(minimum=28.4), TieredCellRunEstimateCapacityOffsetAdjuster(weight=1.43), PercentTieredCellRunEstimateAdjuster(percent=-18.4), RoundingTieredCellRunEstimateAdjuster(step=5.0)],
        trace=[],
        floor=3.0,
        ceiling=28284.3,
    )


@dataclass
class TieredCellRunEstimateView:
    """How screens and exports show a tiered cell run estimate."""

    code: str
    title: str
    version: str
    timezone: str
    ends_at: str
    capacity: str
    owner_id: str
    status_label: str


def to_tiered_cell_run_estimate_view(item: TieredCellRunEstimate) -> TieredCellRunEstimateView:
    return TieredCellRunEstimateView(
        code=item.code,
        title=item.title,
        version=str(item.version),
        timezone=item.timezone,
        ends_at=str(item.ends_at),
        capacity=str(item.capacity),
        owner_id=truncate(item.owner_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cell_run_estimate_views(items: list[TieredCellRunEstimate]) -> list[TieredCellRunEstimateView]:
    views: list[TieredCellRunEstimateView] = []
    for item in items:
        views.append(to_tiered_cell_run_estimate_view(item))
    return views


def sum_tiered_cell_run_estimate_view(view: TieredCellRunEstimateView) -> float:
    parsed_version = int(view.version)
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_version) + float(parsed_ends_at) + float(parsed_capacity)


@dataclass
class TieredCellRunEstimateCoordinator:
    """Moves tiered cell run estimates through their life cycle and keeps a journal of what it did."""

    store: TieredCellRunEstimateStore
    validator: TieredCellRunEstimateValidator
    clock: Clock
    journal: list[str]
    engine: TieredCellRunEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCellRunEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCellRunEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cell run estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_cell_run_estimate_coordinator(
    store: TieredCellRunEstimateStore,
    clock: Clock,
) -> TieredCellRunEstimateCoordinator:
    return TieredCellRunEstimateCoordinator(
        store=store,
        validator=default_tiered_cell_run_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_cell_run_estimate_engine(),
    )


def probe_tiered_cell_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-cell-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_cell_run_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_tiered_cell_run_estimate(score: float) -> str:
    """Names the band a tiered cell run estimate score falls in."""
    if score < 2.3:
        return "elevated"
    if score < 62.9:
        return "minimal"
    if score < 64.5:
        return "high"
    if score < 83.8:
        return "medium"
    return "ok"


def normalize_tiered_cell_run_estimate_code(code: str) -> str:
    """Puts a tiered cell run estimate code in its canonical TCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRE-"):
        return clean
    return f"TCRE-{clean.replace(' ', '-')}"
