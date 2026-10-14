"""Weighted shadow adjustments: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedShadowAdjustmentStatus(StrEnum):
    """Where a weighted shadow adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedShadowAdjustment:
    """A weighted shadow adjustment as the shadow team keeps it."""

    code: str
    title: str
    drift: float
    quantity: int
    revision: int
    window_days: int
    discount: float
    batch_size: int
    job_id: str
    row_count: int
    status: WeightedShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowAdjustmentStatus) -> bool:
        match self.status:
            case WeightedShadowAdjustmentStatus.DRAFT:
                return next_ == WeightedShadowAdjustmentStatus.PENDING or next_ == WeightedShadowAdjustmentStatus.CLOSED
            case WeightedShadowAdjustmentStatus.PENDING:
                return next_ == WeightedShadowAdjustmentStatus.SUSPENDED
            case WeightedShadowAdjustmentStatus.ACTIVE:
                match next_:
                    case WeightedShadowAdjustmentStatus.SUSPENDED | WeightedShadowAdjustmentStatus.CLOSED:
                        return True
                return False
            case WeightedShadowAdjustmentStatus.SUSPENDED:
                return next_ == WeightedShadowAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: WeightedShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) + float(self.window_days), 2)

    def copy(self) -> WeightedShadowAdjustment:
        return WeightedShadowAdjustment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            quantity=self.quantity,
            revision=self.revision,
            window_days=self.window_days,
            discount=self.discount,
            batch_size=self.batch_size,
            job_id=self.job_id,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_shadow_adjustment(code: str, title: str) -> WeightedShadowAdjustment:
    """Starts a weighted shadow adjustment in status draft."""
    return WeightedShadowAdjustment(
        code=code,
        title=title,
        drift=0.0,
        quantity=0,
        revision=0,
        window_days=0,
        discount=0.0,
        batch_size=0,
        job_id="",
        row_count=0,
        status=WeightedShadowAdjustmentStatus.DRAFT,
    )


class WeightedShadowAdjustmentRule(Protocol):
    """A rule a weighted shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowAdjustment) -> list[str]: ...


@dataclass
class WeightedShadowAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: WeightedShadowAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowAdjustmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedShadowAdjustment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: WeightedShadowAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: WeightedShadowAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowAdjustmentValidator:
    """Runs every rule of a weighted shadow adjustment."""

    rules: list[WeightedShadowAdjustmentRule]

    def validate(self, item: WeightedShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_adjustment_validator() -> WeightedShadowAdjustmentValidator:
    return WeightedShadowAdjustmentValidator(
        rules=[WeightedShadowAdjustmentCodeLengthRule(max_length=120), WeightedShadowAdjustmentRevisionRangeRule(min=32, max=3600), WeightedShadowAdjustmentRequiredCodeRule(message="weighted shadow adjustment needs an entry"), WeightedShadowAdjustmentTitleLengthRule(max_length=64)],
    )


class WeightedShadowAdjustmentStore(Protocol):
    """Keeps weighted shadow adjustments by code."""

    def find(self, code: str) -> WeightedShadowAdjustment | None: ...

    def save(self, item: WeightedShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowAdjustment]: ...


@dataclass
class MemoryWeightedShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> WeightedShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowAdjustment) -> None:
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

    def list(self) -> list[WeightedShadowAdjustment]:
        out: list[WeightedShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_adjustment_store() -> WeightedShadowAdjustmentStore:
    return MemoryWeightedShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedWeightedShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowAdjustmentStore
    entries: dict[str, WeightedShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowAdjustment]:
        return self.inner.list()


def new_cached_weighted_shadow_adjustment_store(
    inner: MemoryWeightedShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowAdjustmentStore:
    return CachedWeightedShadowAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowAdjustmentQuery:
    """Selects weighted shadow adjustments. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowAdjustment]) -> list[WeightedShadowAdjustment]:
        matched: list[WeightedShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_adjustments(
    store: WeightedShadowAdjustmentStore,
    query: WeightedShadowAdjustmentQuery,
) -> list[WeightedShadowAdjustment]:
    return query.apply(store.list())


class WeightedShadowAdjustmentStep(Protocol):
    """One step of the weighted shadow adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float: ...


@dataclass
class MinimumWeightedShadowAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleWeightedShadowAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedShadowAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedShadowAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedShadowAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedShadowAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedShadowAdjustmentEngine:
    """Runs the weighted shadow adjustment steps in order and keeps a trace of each."""

    steps: list[WeightedShadowAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedShadowAdjustment) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedShadowAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_shadow_adjustment_engine(flags: Registry) -> WeightedShadowAdjustmentEngine:
    return WeightedShadowAdjustmentEngine(
        steps=[MinimumWeightedShadowAdjustmentAdjuster(minimum=1.4), TitleWeightedShadowAdjustmentAdjuster(factors={"south": 0.92, "central": 1.18, "west": 0.86}), RoundingWeightedShadowAdjustmentAdjuster(step=0.5), FlaggedWeightedShadowAdjustmentAdjuster(flags=flags, flag="weighted-shadow-adjustment-scheduled", percent=9.6), TieredWeightedShadowAdjustmentAdjuster(bounds=[5361.0, 8908.0], rates=[0.98, 1.05])],
        trace=[],
        floor=2.9,
        ceiling=81943.5,
    )


@dataclass
class WeightedShadowAdjustmentReport:
    """Totals of weighted shadow adjustments by title."""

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


def build_weighted_shadow_adjustment_report(
    title: str,
    items: list[WeightedShadowAdjustment],
    clock: Clock,
) -> WeightedShadowAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedShadowAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_shadow_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39909.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39909.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_shadow_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-shadow-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_shadow_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_shadow_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
