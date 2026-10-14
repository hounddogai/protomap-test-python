"""Manual classification baselines: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualClassificationBaselineStatus(StrEnum):
    """Where a manual classification baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualClassificationBaseline:
    """A manual classification baseline as the classification team keeps it."""

    code: str
    label: str
    retries: int
    updated_at: int
    tags: list[str]
    capacity: int
    status: ManualClassificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualClassificationBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualClassificationBaselineStatus) -> bool:
        match self.status:
            case ManualClassificationBaselineStatus.PLANNED:
                return next_ == ManualClassificationBaselineStatus.CANCELLED
            case ManualClassificationBaselineStatus.SCHEDULED:
                match next_:
                    case ManualClassificationBaselineStatus.CANCELLED:
                        return True
                return False
            case ManualClassificationBaselineStatus.IN_PROGRESS:
                match next_:
                    case ManualClassificationBaselineStatus.CANCELLED:
                        return True
                return False
            case ManualClassificationBaselineStatus.COMPLETED:
                return next_ == ManualClassificationBaselineStatus.CANCELLED
        return False

    def move_to(self, next_: ManualClassificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual classification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) * float(self.retries), 2)

    def copy(self) -> ManualClassificationBaseline:
        return ManualClassificationBaseline(
            code=self.code,
            label=self.label,
            retries=self.retries,
            updated_at=self.updated_at,
            tags=self.tags,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_classification_baseline(code: str, label: str) -> ManualClassificationBaseline:
    """Starts a manual classification baseline in status planned."""
    return ManualClassificationBaseline(
        code=code,
        label=label,
        retries=0,
        updated_at=0,
        tags=[],
        capacity=0,
        status=ManualClassificationBaselineStatus.PLANNED,
    )


class ManualClassificationBaselineRule(Protocol):
    """A rule a manual classification baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualClassificationBaseline) -> list[str]: ...


@dataclass
class ManualClassificationBaselineRequiredLabelRule:
    message: str

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualClassificationBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualClassificationBaselineAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class ManualClassificationBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualClassificationBaselineCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ManualClassificationBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ManualClassificationBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualClassificationBaselineValidator:
    """Runs every rule of a manual classification baseline."""

    rules: list[ManualClassificationBaselineRule]

    def validate(self, item: ManualClassificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualClassificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualClassificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_classification_baseline_validator() -> ManualClassificationBaselineValidator:
    return ManualClassificationBaselineValidator(
        rules=[ManualClassificationBaselineRequiredLabelRule(message="manual classification baseline needs a value"), ManualClassificationBaselineTagsLimitRule(max_count=120, banned=["pending"]), ManualClassificationBaselineAllowedLabelRule(allowed=[]), ManualClassificationBaselineLabelLengthRule(max_length=255), ManualClassificationBaselineCapacityRangeRule(min=16, max=32), ManualClassificationBaselineCodePrefixRule(prefix="X")],
    )


class ManualClassificationBaselineStore(Protocol):
    """Keeps manual classification baselines by code."""

    def find(self, code: str) -> ManualClassificationBaseline | None: ...

    def save(self, item: ManualClassificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualClassificationBaseline]: ...


@dataclass
class MemoryManualClassificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualClassificationBaseline]
    order: list[str]

    def find(self, code: str) -> ManualClassificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualClassificationBaseline) -> None:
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

    def list(self) -> list[ManualClassificationBaseline]:
        out: list[ManualClassificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_classification_baseline_store() -> ManualClassificationBaselineStore:
    return MemoryManualClassificationBaselineStore(items={}, order=[])


@dataclass
class CachedManualClassificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualClassificationBaselineStore
    entries: dict[str, ManualClassificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualClassificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualClassificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualClassificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualClassificationBaseline]:
        return self.inner.list()


def new_cached_manual_classification_baseline_store(
    inner: MemoryManualClassificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualClassificationBaselineStore:
    return CachedManualClassificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualClassificationBaselineQuery:
    """Selects manual classification baselines. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualClassificationBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualClassificationBaseline]) -> list[ManualClassificationBaseline]:
        matched: list[ManualClassificationBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_classification_baselines(
    store: ManualClassificationBaselineStore,
    query: ManualClassificationBaselineQuery,
) -> list[ManualClassificationBaseline]:
    return query.apply(store.list())


class ManualClassificationBaselineAdjuster(Protocol):
    """One step of the manual classification baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float: ...


@dataclass
class PercentManualClassificationBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualClassificationBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualClassificationBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelManualClassificationBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualClassificationBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualClassificationBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualClassificationBaselineEngine:
    """Runs the manual classification baseline steps in order and keeps a trace of each."""

    steps: list[ManualClassificationBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualClassificationBaseline) -> float:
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

    def evaluate_all(self, items: list[ManualClassificationBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_classification_baseline_engine(flags: Registry) -> ManualClassificationBaselineEngine:
    return ManualClassificationBaselineEngine(
        steps=[PercentManualClassificationBaselineAdjuster(percent=24.2), CapManualClassificationBaselineAdjuster(cap=17261.0), FlaggedManualClassificationBaselineAdjuster(flags=flags, flag="manual-classification-baseline-batched", percent=9.5), LabelManualClassificationBaselineAdjuster(factors={"retail": 1.02}), MinimumManualClassificationBaselineAdjuster(minimum=12.5)],
        trace=[],
        floor=4.9,
        ceiling=83587.6,
    )


@dataclass
class ManualClassificationBaselineManager:
    """Moves manual classification baselines through their life cycle and keeps a journal of what it did."""

    store: ManualClassificationBaselineStore
    validator: ManualClassificationBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ManualClassificationBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualClassificationBaselineStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualClassificationBaselineStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual classification baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_classification_baseline_manager(
    store: ManualClassificationBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ManualClassificationBaselineManager:
    return ManualClassificationBaselineManager(
        store=store,
        validator=default_manual_classification_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_classification_baseline_engine(flags),
    )


def manual_classification_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_manual_classification_baseline(score: float) -> str:
    """Names the band a manual classification baseline score falls in."""
    if score < 43.6:
        return "minimal"
    if score < 59.6:
        return "ok"
    return "low"


def merge_manual_classification_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
