"""Export targets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ExportTargetStatus(StrEnum):
    """Where a export target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportTarget:
    """A export target. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    tags: list[str]
    rate: float
    weight: float
    description: str
    status: ExportTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportTargetStatus) -> bool:
        match self.status:
            case ExportTargetStatus.PROPOSED:
                return next_ == ExportTargetStatus.REJECTED
            case ExportTargetStatus.APPROVED:
                return next_ == ExportTargetStatus.REJECTED or next_ == ExportTargetStatus.WITHDRAWN
            case ExportTargetStatus.REJECTED:
                match next_:
                    case ExportTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExportTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.weight - self.rate, 2)

    def copy(self) -> ExportTarget:
        return ExportTarget(
            code=self.code,
            label=self.label,
            discount=self.discount,
            tags=self.tags,
            rate=self.rate,
            weight=self.weight,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_target(code: str, label: str) -> ExportTarget:
    """Starts a export target in status proposed."""
    return ExportTarget(
        code=code,
        label=label,
        discount=0.0,
        tags=[],
        rate=0.0,
        weight=0.0,
        description="",
        status=ExportTargetStatus.PROPOSED,
    )


class ExportTargetRule(Protocol):
    """A rule a export target must pass. Check returns its problems, or none."""

    def check(self, item: ExportTarget) -> list[str]: ...


@dataclass
class ExportTargetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ExportTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class ExportTargetRateRangeRule:
    min: float
    max: float

    def check(self, item: ExportTarget) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ExportTargetCodePrefixRule:
    prefix: str

    def check(self, item: ExportTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportTargetLabelLengthRule:
    max_length: int

    def check(self, item: ExportTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportTargetValidator:
    """Runs every rule of a export target."""

    rules: list[ExportTargetRule]

    def validate(self, item: ExportTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_target_validator() -> ExportTargetValidator:
    return ExportTargetValidator(
        rules=[ExportTargetAllowedLabelRule(allowed=["legacy", "rolling"]), ExportTargetRateRangeRule(min=9.4, max=3362.8), ExportTargetCodePrefixRule(prefix="OPS"), ExportTargetLabelLengthRule(max_length=3600)],
    )


class ExportTargetStore(Protocol):
    """Keeps export targets by code."""

    def find(self, code: str) -> ExportTarget | None: ...

    def save(self, item: ExportTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportTarget]: ...


@dataclass
class MemoryExportTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportTarget]
    order: list[str]

    def find(self, code: str) -> ExportTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportTarget) -> None:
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

    def list(self) -> list[ExportTarget]:
        out: list[ExportTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_target_store() -> ExportTargetStore:
    return MemoryExportTargetStore(items={}, order=[])


@dataclass
class CachedExportTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportTargetStore
    entries: dict[str, ExportTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportTarget]:
        return self.inner.list()


def new_cached_export_target_store(inner: MemoryExportTargetStore, ttl: int, clock: Clock) -> ExportTargetStore:
    return CachedExportTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportTargetQuery:
    """Selects export targets. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportTarget]) -> list[ExportTarget]:
        matched: list[ExportTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_targets(store: ExportTargetStore, query: ExportTargetQuery) -> list[ExportTarget]:
    return query.apply(store.list())


class ExportTargetFactor(Protocol):
    """One step of the export target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportTarget, value: float) -> float: ...


@dataclass
class LabelExportTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExportTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExportTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExportTargetWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ExportTarget, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentExportTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportTargetEngine:
    """Runs the export target steps in order and keeps a trace of each."""

    steps: list[ExportTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportTarget) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ExportTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_target_engine() -> ExportTargetEngine:
    return ExportTargetEngine(
        steps=[LabelExportTargetAdjuster(factors={"west": 1.28, "central": 0.85, "north": 1.24}), RoundingExportTargetAdjuster(step=0.1), ExportTargetWeightOffsetAdjuster(weight=1.92), PercentExportTargetAdjuster(percent=15.1)],
        trace=[],
        floor=4.7,
        ceiling=78464.4,
    )


@dataclass
class ExportTargetView:
    """How screens and exports show a export target."""

    code: str
    label: str
    discount_text: str
    rate: str
    weight: str
    description_text: str
    status_label: str


def to_export_target_view(item: ExportTarget) -> ExportTargetView:
    return ExportTargetView(
        code=truncate(item.code, 120),
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        weight=format(item.weight, ".2f"),
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_export_target_views(items: list[ExportTarget]) -> list[ExportTargetView]:
    views: list[ExportTargetView] = []
    for item in items:
        views.append(to_export_target_view(item))
    return views


def sum_export_target_view(view: ExportTargetView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight)
    return parsed_discount + parsed_rate + parsed_weight


def export_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_export_target(score: float) -> str:
    """Names the band a export target score falls in."""
    if score < 28.5:
        return "elevated"
    if score < 29.0:
        return "high"
    return "critical"


def export_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def export_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73912.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73912.0:
            break
        spent += amount
        accepted += 1
    return accepted
