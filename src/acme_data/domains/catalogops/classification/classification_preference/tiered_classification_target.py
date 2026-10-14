"""Tiered classification targets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredClassificationTargetStatus(StrEnum):
    """Where a tiered classification target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredClassificationTarget:
    """A tiered classification target as the classification team keeps it."""

    code: str
    label: str
    phone: str
    schema_version: int
    retries: int
    visible: bool
    threshold: float
    batch_size: int
    starts_at: int
    owner_id: str
    segment: str
    status: TieredClassificationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredClassificationTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredClassificationTargetStatus) -> bool:
        match self.status:
            case TieredClassificationTargetStatus.CREATED:
                match next_:
                    case TieredClassificationTargetStatus.VALIDATED | TieredClassificationTargetStatus.PUBLISHED:
                        return True
                return False
            case TieredClassificationTargetStatus.VALIDATED:
                return next_ == TieredClassificationTargetStatus.RETIRED
            case TieredClassificationTargetStatus.PUBLISHED:
                match next_:
                    case TieredClassificationTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredClassificationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered classification target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'tiered classification target'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.starts_at) - float(self.batch_size), 2)

    def copy(self) -> TieredClassificationTarget:
        return TieredClassificationTarget(
            code=self.code,
            label=self.label,
            phone=self.phone,
            schema_version=self.schema_version,
            retries=self.retries,
            visible=self.visible,
            threshold=self.threshold,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_classification_target(code: str, label: str) -> TieredClassificationTarget:
    """Starts a tiered classification target in status created."""
    return TieredClassificationTarget(
        code=code,
        label=label,
        phone="",
        schema_version=0,
        retries=0,
        visible=False,
        threshold=0.0,
        batch_size=0,
        starts_at=0,
        owner_id="",
        segment="",
        status=TieredClassificationTargetStatus.CREATED,
    )


class TieredClassificationTargetRule(Protocol):
    """A rule a tiered classification target must pass. Check returns its problems, or none."""

    def check(self, item: TieredClassificationTarget) -> list[str]: ...


@dataclass
class TieredClassificationTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredClassificationTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredClassificationTargetRequiredLabelRule:
    message: str

    def check(self, item: TieredClassificationTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredClassificationTargetOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredClassificationTarget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredClassificationTargetVisibleGuardRule:
    limit: int

    def check(self, item: TieredClassificationTarget) -> list[str]:
        if item.visible and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while visible"]
        return []


@dataclass
class TieredClassificationTargetBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredClassificationTarget) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class TieredClassificationTargetValidator:
    """Runs every rule of a tiered classification target."""

    rules: list[TieredClassificationTargetRule]

    def validate(self, item: TieredClassificationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredClassificationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredClassificationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_classification_target_validator() -> TieredClassificationTargetValidator:
    return TieredClassificationTargetValidator(
        rules=[TieredClassificationTargetAllowedCodeRule(allowed=[]), TieredClassificationTargetRequiredLabelRule(message="tiered classification target needs a value"), TieredClassificationTargetOwnerIdLengthRule(max_length=3600), TieredClassificationTargetVisibleGuardRule(limit=1000), TieredClassificationTargetBatchSizeRangeRule(min=64, max=120)],
    )


class TieredClassificationTargetStore(Protocol):
    """Keeps tiered classification targets by code."""

    def find(self, code: str) -> TieredClassificationTarget | None: ...

    def save(self, item: TieredClassificationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredClassificationTarget]: ...


@dataclass
class MemoryTieredClassificationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredClassificationTarget]
    order: list[str]

    def find(self, code: str) -> TieredClassificationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredClassificationTarget) -> None:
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

    def list(self) -> list[TieredClassificationTarget]:
        out: list[TieredClassificationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_classification_target_store() -> TieredClassificationTargetStore:
    return MemoryTieredClassificationTargetStore(items={}, order=[])


@dataclass
class CachedTieredClassificationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredClassificationTargetStore
    entries: dict[str, TieredClassificationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredClassificationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredClassificationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredClassificationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredClassificationTarget]:
        return self.inner.list()


def new_cached_tiered_classification_target_store(
    inner: MemoryTieredClassificationTargetStore,
    ttl: int,
    clock: Clock,
) -> TieredClassificationTargetStore:
    return CachedTieredClassificationTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredClassificationTargetQuery:
    """Selects tiered classification targets. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredClassificationTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredClassificationTarget]) -> list[TieredClassificationTarget]:
        matched: list[TieredClassificationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_classification_targets(
    store: TieredClassificationTargetStore,
    query: TieredClassificationTargetQuery,
) -> list[TieredClassificationTarget]:
    return query.apply(store.list())


class TieredClassificationTargetModifier(Protocol):
    """One step of the tiered classification target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredClassificationTarget, value: float) -> float: ...


@dataclass
class TieredTieredClassificationTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredClassificationTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredClassificationTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredClassificationTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentTieredClassificationTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredClassificationTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredClassificationTargetEngine:
    """Runs the tiered classification target steps in order and keeps a trace of each."""

    steps: list[TieredClassificationTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredClassificationTarget) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredClassificationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_classification_target_engine() -> TieredClassificationTargetEngine:
    return TieredClassificationTargetEngine(
        steps=[TieredTieredClassificationTargetAdjuster(bounds=[1950.0, 3121.0, 6543.0], rates=[0.95, 1.09, 1.19]), RoundingTieredClassificationTargetAdjuster(step=0.1), SegmentTieredClassificationTargetAdjuster(factors={"north": 1.27, "west": 1.39})],
        trace=[],
        floor=2.9,
        ceiling=58113.4,
    )


@dataclass
class TieredClassificationTargetView:
    """How screens and exports show a tiered classification target."""

    code: str
    label_text: str
    phone: str
    schema_version_text: str
    retries_text: str
    visible: str
    threshold_text: str
    batch_size_text: str
    starts_at: str
    owner_id: str
    segment: str
    status_label: str


def to_tiered_classification_target_view(item: TieredClassificationTarget) -> TieredClassificationTargetView:
    return TieredClassificationTargetView(
        code=item.code,
        label_text=item.label,
        phone=truncate(item.phone, 40),
        schema_version_text=str(item.schema_version),
        retries_text=str(item.retries),
        visible=f"{item.visible}",
        threshold_text=format(item.threshold, ".2f"),
        batch_size_text=str(item.batch_size),
        starts_at=str(item.starts_at),
        owner_id=item.owner_id,
        segment=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_classification_target_views(
    items: list[TieredClassificationTarget],
) -> list[TieredClassificationTargetView]:
    views: list[TieredClassificationTargetView] = []
    for item in items:
        views.append(to_tiered_classification_target_view(item))
    return views


def sum_tiered_classification_target_view(view: TieredClassificationTargetView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_retries = int(view.retries_text)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_schema_version) + float(parsed_retries) + parsed_threshold


def probe_tiered_classification_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-classification-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_classification_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def tiered_classification_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3055.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3055.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_classification_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
