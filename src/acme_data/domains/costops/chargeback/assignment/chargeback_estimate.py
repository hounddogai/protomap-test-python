"""Chargeback estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ChargebackEstimateStatus(StrEnum):
    """Where a chargeback estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ChargebackEstimate:
    """One chargeback estimate, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    budget: float
    approved: bool
    priority: int
    floor_value: float
    weight: float
    attempts: int
    owner_id: str
    sample_rate: float
    status: ChargebackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackEstimateStatus) -> bool:
        match self.status:
            case ChargebackEstimateStatus.CREATED:
                match next_:
                    case ChargebackEstimateStatus.RETIRED:
                        return True
                return False
            case ChargebackEstimateStatus.VALIDATED:
                match next_:
                    case ChargebackEstimateStatus.PUBLISHED | ChargebackEstimateStatus.RETIRED:
                        return True
                return False
            case ChargebackEstimateStatus.PUBLISHED:
                match next_:
                    case ChargebackEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(self.floor_value - float(self.priority), 2)

    def copy(self) -> ChargebackEstimate:
        return ChargebackEstimate(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            budget=self.budget,
            approved=self.approved,
            priority=self.priority,
            floor_value=self.floor_value,
            weight=self.weight,
            attempts=self.attempts,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_estimate(code: str, label: str) -> ChargebackEstimate:
    """Starts a chargeback estimate in status created."""
    return ChargebackEstimate(
        code=code,
        label=label,
        ratio=0.0,
        budget=0.0,
        approved=False,
        priority=0,
        floor_value=0.0,
        weight=0.0,
        attempts=0,
        owner_id="",
        sample_rate=0.0,
        status=ChargebackEstimateStatus.CREATED,
    )


class ChargebackEstimateRule(Protocol):
    """A rule a chargeback estimate must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackEstimate) -> list[str]: ...


@dataclass
class ChargebackEstimatePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackEstimate) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackEstimateRequiredLabelRule:
    message: str

    def check(self, item: ChargebackEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackEstimateValidator:
    """Runs every rule of a chargeback estimate."""

    rules: list[ChargebackEstimateRule]

    def validate(self, item: ChargebackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_estimate_validator() -> ChargebackEstimateValidator:
    return ChargebackEstimateValidator(
        rules=[ChargebackEstimatePriorityRangeRule(min=16, max=16), ChargebackEstimateRequiredLabelRule(message="chargeback estimate needs a value"), ChargebackEstimateCodeLengthRule(max_length=1000)],
    )


class ChargebackEstimateStore(Protocol):
    """Keeps chargeback estimates by code."""

    def find(self, code: str) -> ChargebackEstimate | None: ...

    def save(self, item: ChargebackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackEstimate]: ...


@dataclass
class MemoryChargebackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackEstimate]
    order: list[str]

    def find(self, code: str) -> ChargebackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackEstimate) -> None:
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

    def list(self) -> list[ChargebackEstimate]:
        out: list[ChargebackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_estimate_store() -> ChargebackEstimateStore:
    return MemoryChargebackEstimateStore(items={}, order=[])


@dataclass
class CachedChargebackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackEstimateStore
    entries: dict[str, ChargebackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackEstimate]:
        return self.inner.list()


def new_cached_chargeback_estimate_store(
    inner: MemoryChargebackEstimateStore,
    ttl: int,
    clock: Clock,
) -> ChargebackEstimateStore:
    return CachedChargebackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackEstimateQuery:
    """Selects chargeback estimates. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackEstimate]) -> list[ChargebackEstimate]:
        matched: list[ChargebackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_estimates(
    store: ChargebackEstimateStore,
    query: ChargebackEstimateQuery,
) -> list[ChargebackEstimate]:
    return query.apply(store.list())


class ChargebackEstimateStep(Protocol):
    """One step of the chargeback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackEstimate, value: float) -> float: ...


@dataclass
class TieredChargebackEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingChargebackEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChargebackEstimateRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ChargebackEstimate, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FlaggedChargebackEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelChargebackEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackEstimateEngine:
    """Runs the chargeback estimate steps in order and keeps a trace of each."""

    steps: list[ChargebackEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackEstimate) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ChargebackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_estimate_engine(flags: Registry) -> ChargebackEstimateEngine:
    return ChargebackEstimateEngine(
        steps=[TieredChargebackEstimateAdjuster(bounds=[2277.0, 5623.0, 6777.0, 7409.0], rates=[1.02, 0.94, 0.87, 1.02]), RoundingChargebackEstimateAdjuster(step=1.0), ChargebackEstimateRatioOffsetAdjuster(weight=1.73), FlaggedChargebackEstimateAdjuster(flags=flags, flag="chargeback-estimate-rolling", percent=3.7), LabelChargebackEstimateAdjuster(factors={"south": 0.97})],
        trace=[],
        floor=0.4,
        ceiling=89355.9,
    )


@dataclass
class ChargebackEstimateView:
    """How screens and exports show a chargeback estimate."""

    code_text: str
    label: str
    ratio: str
    budget: str
    approved: str
    priority_text: str
    floor_value: str
    weight_text: str
    attempts_text: str
    owner_id: str
    sample_rate_text: str
    status_label: str


def to_chargeback_estimate_view(item: ChargebackEstimate) -> ChargebackEstimateView:
    return ChargebackEstimateView(
        code_text=item.code,
        label=truncate(item.label, 120),
        ratio=format(item.ratio, ".2f"),
        budget=format(item.budget, ".2f"),
        approved=f"{item.approved}",
        priority_text=str(item.priority),
        floor_value=format(item.floor_value, ".2f"),
        weight_text=format(item.weight, ".2f"),
        attempts_text=str(item.attempts),
        owner_id=item.owner_id,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_estimate_views(items: list[ChargebackEstimate]) -> list[ChargebackEstimateView]:
    views: list[ChargebackEstimateView] = []
    for item in items:
        views.append(to_chargeback_estimate_view(item))
    return views


def sum_chargeback_estimate_view(view: ChargebackEstimateView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_budget = float(view.budget)
    parsed_priority = int(view.priority_text)
    return parsed_ratio + parsed_budget + float(parsed_priority)


def chargeback_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_chargeback_estimate(score: float) -> str:
    """Names the band a chargeback estimate score falls in."""
    if score < 6.5:
        return "critical"
    if score < 12.4:
        return "ok"
    if score < 41.7:
        return "watch"
    return "high"
