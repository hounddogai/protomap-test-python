"""Weighted view notices: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedViewNoticeStatus(StrEnum):
    """Where a weighted view notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedViewNotice:
    """The record of a weighted view notice and its current status."""

    code: str
    label: str
    updated_at: int
    attributes: dict[str, str]
    amount: float
    ceiling: float
    status: WeightedViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewNoticeStatus) -> bool:
        match self.status:
            case WeightedViewNoticeStatus.DRAFT:
                match next_:
                    case WeightedViewNoticeStatus.CLOSED:
                        return True
                return False
            case WeightedViewNoticeStatus.PENDING:
                match next_:
                    case WeightedViewNoticeStatus.ACTIVE | WeightedViewNoticeStatus.CLOSED:
                        return True
                return False
            case WeightedViewNoticeStatus.ACTIVE:
                match next_:
                    case WeightedViewNoticeStatus.SUSPENDED | WeightedViewNoticeStatus.CLOSED:
                        return True
                return False
            case WeightedViewNoticeStatus.SUSPENDED:
                match next_:
                    case WeightedViewNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted view notice'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.ceiling - float(self.updated_at), 2)

    def copy(self) -> WeightedViewNotice:
        return WeightedViewNotice(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            attributes=self.attributes,
            amount=self.amount,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_view_notice(code: str, label: str) -> WeightedViewNotice:
    """Starts a weighted view notice in status draft."""
    return WeightedViewNotice(
        code=code,
        label=label,
        updated_at=0,
        attributes={},
        amount=0.0,
        ceiling=0.0,
        status=WeightedViewNoticeStatus.DRAFT,
    )


class WeightedViewNoticeRule(Protocol):
    """A rule a weighted view notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewNotice) -> list[str]: ...


@dataclass
class WeightedViewNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedViewNoticeLabelLengthRule:
    max_length: int

    def check(self, item: WeightedViewNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewNoticeCodeLengthRule:
    max_length: int

    def check(self, item: WeightedViewNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewNoticeAllowedLabelRule:
    allowed: list[str]

    def check(self, item: WeightedViewNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class WeightedViewNoticeCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewNotice) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewNoticeCodePrefixRule:
    prefix: str

    def check(self, item: WeightedViewNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedViewNoticeValidator:
    """Runs every rule of a weighted view notice."""

    rules: list[WeightedViewNoticeRule]

    def validate(self, item: WeightedViewNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_notice_validator() -> WeightedViewNoticeValidator:
    return WeightedViewNoticeValidator(
        rules=[WeightedViewNoticeAmountRangeRule(min=5.7, max=1409.7), WeightedViewNoticeLabelLengthRule(max_length=255), WeightedViewNoticeCodeLengthRule(max_length=64), WeightedViewNoticeAllowedLabelRule(allowed=["tiered"]), WeightedViewNoticeCeilingRangeRule(min=7.0, max=2343.2), WeightedViewNoticeCodePrefixRule(prefix="REF")],
    )


class WeightedViewNoticeStore(Protocol):
    """Keeps weighted view notices by code."""

    def find(self, code: str) -> WeightedViewNotice | None: ...

    def save(self, item: WeightedViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewNotice]: ...


@dataclass
class MemoryWeightedViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewNotice]
    order: list[str]

    def find(self, code: str) -> WeightedViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewNotice) -> None:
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

    def list(self) -> list[WeightedViewNotice]:
        out: list[WeightedViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_notice_store() -> WeightedViewNoticeStore:
    return MemoryWeightedViewNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewNoticeStore
    entries: dict[str, WeightedViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewNotice]:
        return self.inner.list()


def new_cached_weighted_view_notice_store(
    inner: MemoryWeightedViewNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewNoticeStore:
    return CachedWeightedViewNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedViewNoticeQuery:
    """Selects weighted view notices. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewNotice]) -> list[WeightedViewNotice]:
        matched: list[WeightedViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_notices(
    store: WeightedViewNoticeStore,
    query: WeightedViewNoticeQuery,
) -> list[WeightedViewNotice]:
    return query.apply(store.list())


class WeightedViewNoticeAdjuster(Protocol):
    """One step of the weighted view notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewNotice, value: float) -> float: ...


@dataclass
class LabelWeightedViewNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedViewNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedViewNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedViewNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedViewNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedViewNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedViewNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedViewNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedViewNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedViewNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedViewNoticeEngine:
    """Runs the weighted view notice steps in order and keeps a trace of each."""

    steps: list[WeightedViewNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedViewNotice) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[WeightedViewNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_view_notice_engine() -> WeightedViewNoticeEngine:
    return WeightedViewNoticeEngine(
        steps=[LabelWeightedViewNoticeAdjuster(factors={"central": 1.31, "east": 1.36}), TieredWeightedViewNoticeAdjuster(bounds=[2504.0, 8856.0], rates=[1.18, 0.97]), PercentWeightedViewNoticeAdjuster(percent=-5.6), MinimumWeightedViewNoticeAdjuster(minimum=31.6), RoundingWeightedViewNoticeAdjuster(step=0.25)],
        trace=[],
        floor=1.3,
        ceiling=66853.7,
    )


def weighted_view_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_weighted_view_notice(score: float) -> str:
    """Names the band a weighted view notice score falls in."""
    if score < 8.6:
        return "medium"
    if score < 47.0:
        return "minimal"
    if score < 66.1:
        return "high"
    return "ok"


def weighted_view_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_view_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-view-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
