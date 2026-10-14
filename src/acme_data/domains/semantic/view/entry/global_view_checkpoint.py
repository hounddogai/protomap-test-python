"""Global view checkpoints: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalViewCheckpointStatus(StrEnum):
    """Where a global view checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalViewCheckpoint:
    """A global view checkpoint as the view team keeps it."""

    code: str
    title: str
    pinned: bool
    created_at: int
    threshold: float
    locale: str
    null_ratio: float
    status: GlobalViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewCheckpointStatus) -> bool:
        match self.status:
            case GlobalViewCheckpointStatus.CREATED:
                return next_ == GlobalViewCheckpointStatus.VALIDATED or next_ == GlobalViewCheckpointStatus.PUBLISHED
            case GlobalViewCheckpointStatus.VALIDATED:
                return next_ == GlobalViewCheckpointStatus.RETIRED
            case GlobalViewCheckpointStatus.PUBLISHED:
                match next_:
                    case GlobalViewCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global view checkpoint'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.created_at) - self.threshold, 2)

    def copy(self) -> GlobalViewCheckpoint:
        return GlobalViewCheckpoint(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            created_at=self.created_at,
            threshold=self.threshold,
            locale=self.locale,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_view_checkpoint(code: str, title: str) -> GlobalViewCheckpoint:
    """Starts a global view checkpoint in status created."""
    return GlobalViewCheckpoint(
        code=code,
        title=title,
        pinned=False,
        created_at=0,
        threshold=0.0,
        locale="",
        null_ratio=0.0,
        status=GlobalViewCheckpointStatus.CREATED,
    )


class GlobalViewCheckpointRule(Protocol):
    """A rule a global view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewCheckpoint) -> list[str]: ...


@dataclass
class GlobalViewCheckpointRequiredCodeRule:
    message: str

    def check(self, item: GlobalViewCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalViewCheckpointThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalViewCheckpoint) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalViewCheckpointRequiredTitleRule:
    message: str

    def check(self, item: GlobalViewCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalViewCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalViewCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class GlobalViewCheckpointCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalViewCheckpoint) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class GlobalViewCheckpointValidator:
    """Runs every rule of a global view checkpoint."""

    rules: list[GlobalViewCheckpointRule]

    def validate(self, item: GlobalViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_checkpoint_validator() -> GlobalViewCheckpointValidator:
    return GlobalViewCheckpointValidator(
        rules=[GlobalViewCheckpointRequiredCodeRule(message="global view checkpoint needs a value"), GlobalViewCheckpointThresholdRangeRule(min=9.5, max=4981.1), GlobalViewCheckpointRequiredTitleRule(message="global view checkpoint needs this field"), GlobalViewCheckpointAllowedCodeRule(allowed=[]), GlobalViewCheckpointCreatedAtRangeRule(min=16, max=64)],
    )


class GlobalViewCheckpointStore(Protocol):
    """Keeps global view checkpoints by code."""

    def find(self, code: str) -> GlobalViewCheckpoint | None: ...

    def save(self, item: GlobalViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalViewCheckpoint]: ...


@dataclass
class MemoryGlobalViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlobalViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalViewCheckpoint) -> None:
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

    def list(self) -> list[GlobalViewCheckpoint]:
        out: list[GlobalViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_view_checkpoint_store() -> GlobalViewCheckpointStore:
    return MemoryGlobalViewCheckpointStore(items={}, order=[])


@dataclass
class CachedGlobalViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalViewCheckpointStore
    entries: dict[str, GlobalViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalViewCheckpoint]:
        return self.inner.list()


def new_cached_global_view_checkpoint_store(
    inner: MemoryGlobalViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlobalViewCheckpointStore:
    return CachedGlobalViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalViewCheckpointQuery:
    """Selects global view checkpoints. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalViewCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalViewCheckpoint]) -> list[GlobalViewCheckpoint]:
        matched: list[GlobalViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_view_checkpoints(
    store: GlobalViewCheckpointStore,
    query: GlobalViewCheckpointQuery,
) -> list[GlobalViewCheckpoint]:
    return query.apply(store.list())


class GlobalViewCheckpointModifier(Protocol):
    """One step of the global view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalViewCheckpoint, value: float) -> float: ...


@dataclass
class TieredGlobalViewCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalViewCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalViewCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalViewCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleGlobalViewCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalViewCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalViewCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalViewCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalViewCheckpointEngine:
    """Runs the global view checkpoint steps in order and keeps a trace of each."""

    steps: list[GlobalViewCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalViewCheckpoint) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[GlobalViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_view_checkpoint_engine() -> GlobalViewCheckpointEngine:
    return GlobalViewCheckpointEngine(
        steps=[TieredGlobalViewCheckpointAdjuster(bounds=[8060.0, 8984.0], rates=[1.13, 1.05]), CapGlobalViewCheckpointAdjuster(cap=48413.0), LocaleGlobalViewCheckpointAdjuster(factors={"south": 0.95}), MinimumGlobalViewCheckpointAdjuster(minimum=10.1)],
        trace=[],
        floor=2.0,
        ceiling=45465.1,
    )


@dataclass
class GlobalViewCheckpointView:
    """How screens and exports show a global view checkpoint."""

    code_text: str
    title: str
    pinned: str
    created_at: str
    threshold: str
    locale_text: str
    null_ratio: str
    status_label: str


def to_global_view_checkpoint_view(item: GlobalViewCheckpoint) -> GlobalViewCheckpointView:
    return GlobalViewCheckpointView(
        code_text=item.code,
        title=truncate(item.title, 80),
        pinned=f"{item.pinned}",
        created_at=str(item.created_at),
        threshold=format(item.threshold, ".2f"),
        locale_text=item.locale,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_view_checkpoint_views(items: list[GlobalViewCheckpoint]) -> list[GlobalViewCheckpointView]:
    views: list[GlobalViewCheckpointView] = []
    for item in items:
        views.append(to_global_view_checkpoint_view(item))
    return views


def sum_global_view_checkpoint_view(view: GlobalViewCheckpointView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_threshold = float(view.threshold)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_created_at) + parsed_threshold + parsed_null_ratio


def normalize_global_view_checkpoint_code(code: str) -> str:
    """Puts a global view checkpoint code in its canonical GVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVC-"):
        return clean
    return f"GVC-{clean.replace(' ', '-')}"


def global_view_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
