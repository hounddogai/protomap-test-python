"""Steward estimates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StewardEstimateStatus(StrEnum):
    """Where a steward estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardEstimate:
    """A steward estimate as the steward team keeps it."""

    code: str
    title: str
    created_at: int
    checksum: str
    phone: str
    contact_email: str
    version: int
    visible: bool
    minimum: float
    margin: float
    status: StewardEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardEstimateStatus) -> bool:
        match self.status:
            case StewardEstimateStatus.CREATED:
                return next_ == StewardEstimateStatus.RETIRED
            case StewardEstimateStatus.VALIDATED:
                match next_:
                    case StewardEstimateStatus.PUBLISHED:
                        return True
                return False
            case StewardEstimateStatus.PUBLISHED:
                match next_:
                    case StewardEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'steward estimate'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.margin - float(self.created_at), 2)

    def copy(self) -> StewardEstimate:
        return StewardEstimate(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            checksum=self.checksum,
            phone=self.phone,
            contact_email=self.contact_email,
            version=self.version,
            visible=self.visible,
            minimum=self.minimum,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_estimate(code: str, title: str) -> StewardEstimate:
    """Starts a steward estimate in status created."""
    return StewardEstimate(
        code=code,
        title=title,
        created_at=0,
        checksum="",
        phone="",
        contact_email="",
        version=0,
        visible=False,
        minimum=0.0,
        margin=0.0,
        status=StewardEstimateStatus.CREATED,
    )


class StewardEstimateRule(Protocol):
    """A rule a steward estimate must pass. Check returns its problems, or none."""

    def check(self, item: StewardEstimate) -> list[str]: ...


@dataclass
class StewardEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StewardEstimate) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardEstimateRequiredPhoneRule:
    message: str

    def check(self, item: StewardEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardEstimateCodeLengthRule:
    max_length: int

    def check(self, item: StewardEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardEstimateRequiredCodeRule:
    message: str

    def check(self, item: StewardEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardEstimateMarginRangeRule:
    min: float
    max: float

    def check(self, item: StewardEstimate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StewardEstimateRequiredTitleRule:
    message: str

    def check(self, item: StewardEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardEstimateValidator:
    """Runs every rule of a steward estimate."""

    rules: list[StewardEstimateRule]

    def validate(self, item: StewardEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_estimate_validator() -> StewardEstimateValidator:
    return StewardEstimateValidator(
        rules=[StewardEstimateCreatedAtRangeRule(min=64, max=120), StewardEstimateRequiredPhoneRule(message="steward estimate needs this field"), StewardEstimateCodeLengthRule(max_length=64), StewardEstimateRequiredCodeRule(message="steward estimate needs a value"), StewardEstimateMarginRangeRule(min=2.9, max=3970.1), StewardEstimateRequiredTitleRule(message="steward estimate needs this field")],
    )


class StewardEstimateStore(Protocol):
    """Keeps steward estimates by code."""

    def find(self, code: str) -> StewardEstimate | None: ...

    def save(self, item: StewardEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardEstimate]: ...


@dataclass
class MemoryStewardEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardEstimate]
    order: list[str]

    def find(self, code: str) -> StewardEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardEstimate) -> None:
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

    def list(self) -> list[StewardEstimate]:
        out: list[StewardEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_estimate_store() -> StewardEstimateStore:
    return MemoryStewardEstimateStore(items={}, order=[])


@dataclass
class CachedStewardEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardEstimateStore
    entries: dict[str, StewardEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardEstimate]:
        return self.inner.list()


def new_cached_steward_estimate_store(
    inner: MemoryStewardEstimateStore,
    ttl: int,
    clock: Clock,
) -> StewardEstimateStore:
    return CachedStewardEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardEstimateQuery:
    """Selects steward estimates. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardEstimate]) -> list[StewardEstimate]:
        matched: list[StewardEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_estimates(store: StewardEstimateStore, query: StewardEstimateQuery) -> list[StewardEstimate]:
    return query.apply(store.list())


class StewardEstimateModifier(Protocol):
    """One step of the steward estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardEstimate, value: float) -> float: ...


@dataclass
class TitleStewardEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StewardEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardEstimateCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: StewardEstimate, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentStewardEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStewardEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardEstimateEngine:
    """Runs the steward estimate steps in order and keeps a trace of each."""

    steps: list[StewardEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardEstimate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_estimate_engine() -> StewardEstimateEngine:
    return StewardEstimateEngine(
        steps=[TitleStewardEstimateAdjuster(factors={"central": 1.13}), StewardEstimateCreatedAtOffsetAdjuster(weight=0.31), PercentStewardEstimateAdjuster(percent=-22.2), RoundingStewardEstimateAdjuster(step=1.0)],
        trace=[],
        floor=0.8,
        ceiling=77066.2,
    )


@dataclass
class StewardEstimateView:
    """How screens and exports show a steward estimate."""

    code: str
    title: str
    created_at: str
    checksum: str
    phone_text: str
    contact_email: str
    version: str
    visible: str
    minimum: str
    margin_text: str
    status_label: str


def to_steward_estimate_view(item: StewardEstimate) -> StewardEstimateView:
    return StewardEstimateView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        checksum=item.checksum,
        phone_text=item.phone,
        contact_email=item.contact_email,
        version=str(item.version),
        visible=f"{item.visible}",
        minimum=format(item.minimum, ".2f"),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_estimate_views(items: list[StewardEstimate]) -> list[StewardEstimateView]:
    views: list[StewardEstimateView] = []
    for item in items:
        views.append(to_steward_estimate_view(item))
    return views


def sum_steward_estimate_view(view: StewardEstimateView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_version = int(view.version)
    parsed_minimum = float(view.minimum)
    return float(parsed_created_at) + float(parsed_version) + parsed_minimum


def steward_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
