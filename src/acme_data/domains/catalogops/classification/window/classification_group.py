"""Classification groups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ClassificationGroupStatus(StrEnum):
    """Where a classification group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationGroup:
    """One classification group, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    ratio: float
    bytes_scanned: int
    freshness_hours: int
    currency: str
    external_ref: str
    window_days: int
    null_ratio: float
    budget: float
    status: ClassificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationGroupStatus) -> bool:
        match self.status:
            case ClassificationGroupStatus.REQUESTED:
                return next_ == ClassificationGroupStatus.REVOKED or next_ == ClassificationGroupStatus.EXPIRED
            case ClassificationGroupStatus.GRANTED:
                return next_ == ClassificationGroupStatus.REVOKED
            case ClassificationGroupStatus.REVOKED:
                return next_ == ClassificationGroupStatus.EXPIRED
        return False

    def move_to(self, next_: ClassificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.budget * self.ratio, 2)

    def copy(self) -> ClassificationGroup:
        return ClassificationGroup(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            external_ref=self.external_ref,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_group(code: str, label: str) -> ClassificationGroup:
    """Starts a classification group in status requested."""
    return ClassificationGroup(
        code=code,
        label=label,
        ends_at=0,
        ratio=0.0,
        bytes_scanned=0,
        freshness_hours=0,
        currency="",
        external_ref="",
        window_days=0,
        null_ratio=0.0,
        budget=0.0,
        status=ClassificationGroupStatus.REQUESTED,
    )


class ClassificationGroupRule(Protocol):
    """A rule a classification group must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationGroup) -> list[str]: ...


@dataclass
class ClassificationGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationGroup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ClassificationGroupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationGroup) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationGroupLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationGroupCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationGroupCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationGroupValidator:
    """Runs every rule of a classification group."""

    rules: list[ClassificationGroupRule]

    def validate(self, item: ClassificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_group_validator() -> ClassificationGroupValidator:
    return ClassificationGroupValidator(
        rules=[ClassificationGroupEndsAtRangeRule(min=16, max=64), ClassificationGroupBytesScannedRangeRule(min=64, max=3600), ClassificationGroupLabelLengthRule(max_length=64), ClassificationGroupCodeLengthRule(max_length=3600), ClassificationGroupCodePrefixRule(prefix="X")],
    )


class ClassificationGroupStore(Protocol):
    """Keeps classification groups by code."""

    def find(self, code: str) -> ClassificationGroup | None: ...

    def save(self, item: ClassificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationGroup]: ...


@dataclass
class MemoryClassificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationGroup]
    order: list[str]

    def find(self, code: str) -> ClassificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationGroup) -> None:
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

    def list(self) -> list[ClassificationGroup]:
        out: list[ClassificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_group_store() -> ClassificationGroupStore:
    return MemoryClassificationGroupStore(items={}, order=[])


@dataclass
class CachedClassificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationGroupStore
    entries: dict[str, ClassificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationGroup]:
        return self.inner.list()


def new_cached_classification_group_store(
    inner: MemoryClassificationGroupStore,
    ttl: int,
    clock: Clock,
) -> ClassificationGroupStore:
    return CachedClassificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationGroupQuery:
    """Selects classification groups. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationGroup]) -> list[ClassificationGroup]:
        matched: list[ClassificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_groups(
    store: ClassificationGroupStore,
    query: ClassificationGroupQuery,
) -> list[ClassificationGroup]:
    return query.apply(store.list())


class ClassificationGroupModifier(Protocol):
    """One step of the classification group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationGroup, value: float) -> float: ...


@dataclass
class CapClassificationGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedClassificationGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelClassificationGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumClassificationGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationGroupWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ClassificationGroup, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class ClassificationGroupEngine:
    """Runs the classification group steps in order and keeps a trace of each."""

    steps: list[ClassificationGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationGroup) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ClassificationGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_group_engine(flags: Registry) -> ClassificationGroupEngine:
    return ClassificationGroupEngine(
        steps=[CapClassificationGroupAdjuster(cap=38855.0), TieredClassificationGroupAdjuster(bounds=[4205.0, 6588.0], rates=[1.06, 0.94]), FlaggedClassificationGroupAdjuster(flags=flags, flag="classification-group-manual", percent=7.0), LabelClassificationGroupAdjuster(factors={"east": 0.86, "west": 0.86, "south": 1.01}), MinimumClassificationGroupAdjuster(minimum=10.4), ClassificationGroupWindowDaysOffsetAdjuster(weight=0.38)],
        trace=[],
        floor=2.5,
        ceiling=21595.8,
    )


@dataclass
class ClassificationGroupView:
    """How screens and exports show a classification group."""

    code: str
    label: str
    ends_at: str
    ratio: str
    bytes_scanned: str
    freshness_hours: str
    currency: str
    external_ref: str
    window_days: str
    null_ratio: str
    budget_text: str
    status_label: str


def to_classification_group_view(item: ClassificationGroup) -> ClassificationGroupView:
    return ClassificationGroupView(
        code=item.code,
        label=truncate(item.label, 40),
        ends_at=str(item.ends_at),
        ratio=format(item.ratio, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        freshness_hours=str(item.freshness_hours),
        currency=truncate(item.currency, 40),
        external_ref=item.external_ref,
        window_days=str(item.window_days),
        null_ratio=format(item.null_ratio, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_group_views(items: list[ClassificationGroup]) -> list[ClassificationGroupView]:
    views: list[ClassificationGroupView] = []
    for item in items:
        views.append(to_classification_group_view(item))
    return views


def sum_classification_group_view(view: ClassificationGroupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_ends_at) + parsed_ratio + float(parsed_bytes_scanned)


def classification_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97072.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97072.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classification_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
