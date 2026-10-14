"""Adaptive join path bundles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveJoinPathBundleStatus(StrEnum):
    """Where a adaptive join path bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveJoinPathBundle:
    """The record of a adaptive join path bundle and its current status."""

    code: str
    name: str
    threshold: float
    dataset_id: str
    watermark: int
    owner_team: str
    status: AdaptiveJoinPathBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathBundleStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathBundleStatus.DRAFT:
                return next_ == AdaptiveJoinPathBundleStatus.CLOSED
            case AdaptiveJoinPathBundleStatus.PENDING:
                return next_ == AdaptiveJoinPathBundleStatus.ACTIVE or next_ == AdaptiveJoinPathBundleStatus.CLOSED
            case AdaptiveJoinPathBundleStatus.ACTIVE:
                match next_:
                    case AdaptiveJoinPathBundleStatus.SUSPENDED | AdaptiveJoinPathBundleStatus.CLOSED:
                        return True
                return False
            case AdaptiveJoinPathBundleStatus.SUSPENDED:
                return next_ == AdaptiveJoinPathBundleStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveJoinPathBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.watermark) - self.threshold, 2)

    def copy(self) -> AdaptiveJoinPathBundle:
        return AdaptiveJoinPathBundle(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_join_path_bundle(code: str, name: str) -> AdaptiveJoinPathBundle:
    """Starts a adaptive join path bundle in status draft."""
    return AdaptiveJoinPathBundle(
        code=code,
        name=name,
        threshold=0.0,
        dataset_id="",
        watermark=0,
        owner_team="",
        status=AdaptiveJoinPathBundleStatus.DRAFT,
    )


class AdaptiveJoinPathBundleRule(Protocol):
    """A rule a adaptive join path bundle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathBundle) -> list[str]: ...


@dataclass
class AdaptiveJoinPathBundleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveJoinPathBundle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveJoinPathBundleAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: AdaptiveJoinPathBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is blocked"]
        return []


@dataclass
class AdaptiveJoinPathBundleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveJoinPathBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathBundleCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathBundleValidator:
    """Runs every rule of a adaptive join path bundle."""

    rules: list[AdaptiveJoinPathBundleRule]

    def validate(self, item: AdaptiveJoinPathBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveJoinPathBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_bundle_validator() -> AdaptiveJoinPathBundleValidator:
    return AdaptiveJoinPathBundleValidator(
        rules=[AdaptiveJoinPathBundleWatermarkRangeRule(min=255, max=1000), AdaptiveJoinPathBundleAllowedDatasetIdRule(allowed=["tiered"]), AdaptiveJoinPathBundleRequiredCodeRule(message="adaptive join path bundle needs this field"), AdaptiveJoinPathBundleCodeLengthRule(max_length=32)],
    )


class AdaptiveJoinPathBundleStore(Protocol):
    """Keeps adaptive join path bundles by code."""

    def find(self, code: str) -> AdaptiveJoinPathBundle | None: ...

    def save(self, item: AdaptiveJoinPathBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathBundle]: ...


@dataclass
class MemoryAdaptiveJoinPathBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathBundle]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathBundle) -> None:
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

    def list(self) -> list[AdaptiveJoinPathBundle]:
        out: list[AdaptiveJoinPathBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_bundle_store() -> AdaptiveJoinPathBundleStore:
    return MemoryAdaptiveJoinPathBundleStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathBundleStore
    entries: dict[str, AdaptiveJoinPathBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathBundle]:
        return self.inner.list()


def new_cached_adaptive_join_path_bundle_store(
    inner: MemoryAdaptiveJoinPathBundleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathBundleStore:
    return CachedAdaptiveJoinPathBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathBundleQuery:
    """Selects adaptive join path bundles. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathBundle]) -> list[AdaptiveJoinPathBundle]:
        matched: list[AdaptiveJoinPathBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_bundles(
    store: AdaptiveJoinPathBundleStore,
    query: AdaptiveJoinPathBundleQuery,
) -> list[AdaptiveJoinPathBundle]:
    return query.apply(store.list())


class AdaptiveJoinPathBundleStep(Protocol):
    """One step of the adaptive join path bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveJoinPathBundle, value: float) -> float: ...


@dataclass
class RoundingAdaptiveJoinPathBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveJoinPathBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveJoinPathBundleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: AdaptiveJoinPathBundle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class MinimumAdaptiveJoinPathBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveJoinPathBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveJoinPathBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveJoinPathBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveJoinPathBundleEngine:
    """Runs the adaptive join path bundle steps in order and keeps a trace of each."""

    steps: list[AdaptiveJoinPathBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveJoinPathBundle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveJoinPathBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_join_path_bundle_engine() -> AdaptiveJoinPathBundleEngine:
    return AdaptiveJoinPathBundleEngine(
        steps=[RoundingAdaptiveJoinPathBundleAdjuster(step=5.0), AdaptiveJoinPathBundleThresholdOffsetAdjuster(weight=1.24), MinimumAdaptiveJoinPathBundleAdjuster(minimum=20.6), PercentAdaptiveJoinPathBundleAdjuster(percent=-4.9)],
        trace=[],
        floor=4.2,
        ceiling=79629.6,
    )


@dataclass
class AdaptiveJoinPathBundleView:
    """How screens and exports show a adaptive join path bundle."""

    code: str
    name: str
    threshold: str
    dataset_id: str
    watermark_text: str
    owner_team: str
    status_label: str


def to_adaptive_join_path_bundle_view(item: AdaptiveJoinPathBundle) -> AdaptiveJoinPathBundleView:
    return AdaptiveJoinPathBundleView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        watermark_text=str(item.watermark),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_join_path_bundle_views(items: list[AdaptiveJoinPathBundle]) -> list[AdaptiveJoinPathBundleView]:
    views: list[AdaptiveJoinPathBundleView] = []
    for item in items:
        views.append(to_adaptive_join_path_bundle_view(item))
    return views


def sum_adaptive_join_path_bundle_view(view: AdaptiveJoinPathBundleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_watermark = int(view.watermark_text)
    return parsed_threshold + float(parsed_watermark)


@dataclass
class AdaptiveJoinPathBundleService:
    """Moves adaptive join path bundles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveJoinPathBundleStore
    validator: AdaptiveJoinPathBundleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveJoinPathBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveJoinPathBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveJoinPathBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path bundle {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_join_path_bundle_service(
    store: AdaptiveJoinPathBundleStore,
    clock: Clock,
) -> AdaptiveJoinPathBundleService:
    return AdaptiveJoinPathBundleService(
        store=store,
        validator=default_adaptive_join_path_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_join_path_bundle_engine(),
    )


def merge_adaptive_join_path_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_join_path_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_adaptive_join_path_bundle(score: float) -> str:
    """Names the band a adaptive join path bundle score falls in."""
    if score < 34.2:
        return "ok"
    if score < 62.4:
        return "critical"
    return "minimal"
