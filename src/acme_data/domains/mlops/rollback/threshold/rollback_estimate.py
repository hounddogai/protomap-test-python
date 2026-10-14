"""Rollback estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollbackEstimateStatus(StrEnum):
    """Where a rollback estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackEstimate:
    """One rollback estimate, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    ratio: float
    rate: float
    title: str
    retries: int
    quantity: int
    status: RollbackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackEstimateStatus) -> bool:
        match self.status:
            case RollbackEstimateStatus.DRAFT:
                return next_ == RollbackEstimateStatus.CLOSED
            case RollbackEstimateStatus.PENDING:
                return next_ == RollbackEstimateStatus.ACTIVE or next_ == RollbackEstimateStatus.CLOSED
            case RollbackEstimateStatus.ACTIVE:
                return next_ == RollbackEstimateStatus.SUSPENDED
            case RollbackEstimateStatus.SUSPENDED:
                match next_:
                    case RollbackEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback estimate'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate * float(self.quantity), 2)

    def copy(self) -> RollbackEstimate:
        return RollbackEstimate(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            ratio=self.ratio,
            rate=self.rate,
            title=self.title,
            retries=self.retries,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rollback_estimate(code: str, name: str) -> RollbackEstimate:
    """Starts a rollback estimate in status draft."""
    return RollbackEstimate(
        code=code,
        name=name,
        sample_rate=0.0,
        ratio=0.0,
        rate=0.0,
        title="",
        retries=0,
        quantity=0,
        status=RollbackEstimateStatus.DRAFT,
    )


class RollbackEstimateRule(Protocol):
    """A rule a rollback estimate must pass. Check returns its problems, or none."""

    def check(self, item: RollbackEstimate) -> list[str]: ...


@dataclass
class RollbackEstimateRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollbackEstimate) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RollbackEstimateRequiredCodeRule:
    message: str

    def check(self, item: RollbackEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackEstimateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollbackEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class RollbackEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollbackEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackEstimateValidator:
    """Runs every rule of a rollback estimate."""

    rules: list[RollbackEstimateRule]

    def validate(self, item: RollbackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_estimate_validator() -> RollbackEstimateValidator:
    return RollbackEstimateValidator(
        rules=[RollbackEstimateRatioRangeRule(min=0.9, max=3845.3), RollbackEstimateRequiredCodeRule(message="rollback estimate needs a value"), RollbackEstimateAllowedTitleRule(allowed=["regional"]), RollbackEstimateSampleRateRangeRule(min=9.0, max=1207.9)],
    )


class RollbackEstimateStore(Protocol):
    """Keeps rollback estimates by code."""

    def find(self, code: str) -> RollbackEstimate | None: ...

    def save(self, item: RollbackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackEstimate]: ...


@dataclass
class MemoryRollbackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackEstimate]
    order: list[str]

    def find(self, code: str) -> RollbackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackEstimate) -> None:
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

    def list(self) -> list[RollbackEstimate]:
        out: list[RollbackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_estimate_store() -> RollbackEstimateStore:
    return MemoryRollbackEstimateStore(items={}, order=[])


@dataclass
class CachedRollbackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackEstimateStore
    entries: dict[str, RollbackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackEstimate]:
        return self.inner.list()


def new_cached_rollback_estimate_store(
    inner: MemoryRollbackEstimateStore,
    ttl: int,
    clock: Clock,
) -> RollbackEstimateStore:
    return CachedRollbackEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackEstimateQuery:
    """Selects rollback estimates. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackEstimate]) -> list[RollbackEstimate]:
        matched: list[RollbackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_estimates(store: RollbackEstimateStore, query: RollbackEstimateQuery) -> list[RollbackEstimate]:
    return query.apply(store.list())


class RollbackEstimateStep(Protocol):
    """One step of the rollback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackEstimate, value: float) -> float: ...


@dataclass
class CapRollbackEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRollbackEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollbackEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollbackEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollbackEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackEstimateEngine:
    """Runs the rollback estimate steps in order and keeps a trace of each."""

    steps: list[RollbackEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackEstimate) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_estimate_engine(flags: Registry) -> RollbackEstimateEngine:
    return RollbackEstimateEngine(
        steps=[CapRollbackEstimateAdjuster(cap=20947.0), NameRollbackEstimateAdjuster(factors={"retail": 0.88, "east": 1.31, "south": 1.07}), PercentRollbackEstimateAdjuster(percent=-3.5), TieredRollbackEstimateAdjuster(bounds=[5193.0, 6350.0, 7868.0], rates=[0.9, 1.06, 1.03]), FlaggedRollbackEstimateAdjuster(flags=flags, flag="rollback-estimate-fallback", percent=1.4), MinimumRollbackEstimateAdjuster(minimum=0.5)],
        trace=[],
        floor=1.1,
        ceiling=24592.7,
    )


@dataclass
class RollbackEstimateView:
    """How screens and exports show a rollback estimate."""

    code: str
    name: str
    sample_rate_text: str
    ratio_text: str
    rate: str
    title: str
    retries_text: str
    quantity_text: str
    status_label: str


def to_rollback_estimate_view(item: RollbackEstimate) -> RollbackEstimateView:
    return RollbackEstimateView(
        code=item.code,
        name=truncate(item.name, 120),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        title=item.title,
        retries_text=str(item.retries),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_estimate_views(items: list[RollbackEstimate]) -> list[RollbackEstimateView]:
    views: list[RollbackEstimateView] = []
    for item in items:
        views.append(to_rollback_estimate_view(item))
    return views


def sum_rollback_estimate_view(view: RollbackEstimateView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ratio = float(view.ratio_text)
    parsed_rate = float(view.rate)
    return parsed_sample_rate + parsed_ratio + parsed_rate


@dataclass
class RollbackEstimateService:
    """Moves rollback estimates through their life cycle and keeps a journal of what it did."""

    store: RollbackEstimateStore
    validator: RollbackEstimateValidator
    clock: Clock
    journal: list[str]
    engine: RollbackEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_rollback_estimate_service(
    store: RollbackEstimateStore,
    clock: Clock,
    flags: Registry,
) -> RollbackEstimateService:
    return RollbackEstimateService(
        store=store,
        validator=default_rollback_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_estimate_engine(flags),
    )


def rollback_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_rollback_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
