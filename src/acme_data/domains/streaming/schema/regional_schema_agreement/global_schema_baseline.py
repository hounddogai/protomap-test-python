"""Global schema baselines: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalSchemaBaselineStatus(StrEnum):
    """Where a global schema baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalSchemaBaseline:
    """The record of a global schema baseline and its current status."""

    code: str
    label: str
    ratio: float
    threshold: float
    row_count: int
    visible: bool
    phone: str
    notes: str
    model_id: str
    accuracy: float
    created_at: int
    status: GlobalSchemaBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaBaselineStatus) -> bool:
        match self.status:
            case GlobalSchemaBaselineStatus.IDLE:
                match next_:
                    case GlobalSchemaBaselineStatus.STOPPED:
                        return True
                return False
            case GlobalSchemaBaselineStatus.WARMING:
                match next_:
                    case GlobalSchemaBaselineStatus.READY:
                        return True
                return False
            case GlobalSchemaBaselineStatus.READY:
                return next_ == GlobalSchemaBaselineStatus.DRAINING or next_ == GlobalSchemaBaselineStatus.STOPPED
            case GlobalSchemaBaselineStatus.DRAINING:
                match next_:
                    case GlobalSchemaBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalSchemaBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.threshold - float(self.created_at), 2)

    def copy(self) -> GlobalSchemaBaseline:
        return GlobalSchemaBaseline(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            threshold=self.threshold,
            row_count=self.row_count,
            visible=self.visible,
            phone=self.phone,
            notes=self.notes,
            model_id=self.model_id,
            accuracy=self.accuracy,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_schema_baseline(code: str, label: str) -> GlobalSchemaBaseline:
    """Starts a global schema baseline in status idle."""
    return GlobalSchemaBaseline(
        code=code,
        label=label,
        ratio=0.0,
        threshold=0.0,
        row_count=0,
        visible=False,
        phone="",
        notes="",
        model_id="",
        accuracy=0.0,
        created_at=0,
        status=GlobalSchemaBaselineStatus.IDLE,
    )


class GlobalSchemaBaselineRule(Protocol):
    """A rule a global schema baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSchemaBaseline) -> list[str]: ...


@dataclass
class GlobalSchemaBaselineCodeLengthRule:
    max_length: int

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchemaBaselineRequiredLabelRule:
    message: str

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchemaBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class GlobalSchemaBaselineLabelLengthRule:
    max_length: int

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchemaBaselineAllowedNotesRule:
    allowed: list[str]

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class GlobalSchemaBaselineCodePrefixRule:
    prefix: str

    def check(self, item: GlobalSchemaBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalSchemaBaselineValidator:
    """Runs every rule of a global schema baseline."""

    rules: list[GlobalSchemaBaselineRule]

    def validate(self, item: GlobalSchemaBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalSchemaBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSchemaBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schema_baseline_validator() -> GlobalSchemaBaselineValidator:
    return GlobalSchemaBaselineValidator(
        rules=[GlobalSchemaBaselineCodeLengthRule(max_length=120), GlobalSchemaBaselineRequiredLabelRule(message="global schema baseline needs this field"), GlobalSchemaBaselineThresholdRangeRule(min=8.5, max=4811.5), GlobalSchemaBaselineLabelLengthRule(max_length=32), GlobalSchemaBaselineAllowedNotesRule(allowed=["capped", "legacy"]), GlobalSchemaBaselineCodePrefixRule(prefix="ACM")],
    )


class GlobalSchemaBaselineStore(Protocol):
    """Keeps global schema baselines by code."""

    def find(self, code: str) -> GlobalSchemaBaseline | None: ...

    def save(self, item: GlobalSchemaBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchemaBaseline]: ...


@dataclass
class MemoryGlobalSchemaBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchemaBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalSchemaBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchemaBaseline) -> None:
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

    def list(self) -> list[GlobalSchemaBaseline]:
        out: list[GlobalSchemaBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schema_baseline_store() -> GlobalSchemaBaselineStore:
    return MemoryGlobalSchemaBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalSchemaBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchemaBaselineStore
    entries: dict[str, GlobalSchemaBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchemaBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchemaBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchemaBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchemaBaseline]:
        return self.inner.list()


def new_cached_global_schema_baseline_store(
    inner: MemoryGlobalSchemaBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchemaBaselineStore:
    return CachedGlobalSchemaBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSchemaBaselineQuery:
    """Selects global schema baselines. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchemaBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchemaBaseline]) -> list[GlobalSchemaBaseline]:
        matched: list[GlobalSchemaBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schema_baselines(
    store: GlobalSchemaBaselineStore,
    query: GlobalSchemaBaselineQuery,
) -> list[GlobalSchemaBaseline]:
    return query.apply(store.list())


class GlobalSchemaBaselineFactor(Protocol):
    """One step of the global schema baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSchemaBaseline, value: float) -> float: ...


@dataclass
class GlobalSchemaBaselineRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: GlobalSchemaBaseline, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentGlobalSchemaBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalSchemaBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalSchemaBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalSchemaBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalSchemaBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalSchemaBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalSchemaBaselineEngine:
    """Runs the global schema baseline steps in order and keeps a trace of each."""

    steps: list[GlobalSchemaBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalSchemaBaseline) -> float:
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

    def evaluate_all(self, items: list[GlobalSchemaBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_schema_baseline_engine(flags: Registry) -> GlobalSchemaBaselineEngine:
    return GlobalSchemaBaselineEngine(
        steps=[GlobalSchemaBaselineRatioOffsetAdjuster(weight=1.35), PercentGlobalSchemaBaselineAdjuster(percent=-11.4), FlaggedGlobalSchemaBaselineAdjuster(flags=flags, flag="global-schema-baseline-batched", percent=3.1), CapGlobalSchemaBaselineAdjuster(cap=16247.0)],
        trace=[],
        floor=3.4,
        ceiling=26917.2,
    )


@dataclass
class GlobalSchemaBaselineView:
    """How screens and exports show a global schema baseline."""

    code: str
    label: str
    ratio: str
    threshold: str
    row_count: str
    visible: str
    phone: str
    notes: str
    model_id: str
    accuracy: str
    created_at: str
    status_label: str


def to_global_schema_baseline_view(item: GlobalSchemaBaseline) -> GlobalSchemaBaselineView:
    return GlobalSchemaBaselineView(
        code=truncate(item.code, 120),
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        row_count=str(item.row_count),
        visible=f"{item.visible}",
        phone=item.phone,
        notes=item.notes,
        model_id=item.model_id,
        accuracy=format(item.accuracy, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_schema_baseline_views(items: list[GlobalSchemaBaseline]) -> list[GlobalSchemaBaselineView]:
    views: list[GlobalSchemaBaselineView] = []
    for item in items:
        views.append(to_global_schema_baseline_view(item))
    return views


def sum_global_schema_baseline_view(view: GlobalSchemaBaselineView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_threshold = float(view.threshold)
    parsed_row_count = int(view.row_count)
    return parsed_ratio + parsed_threshold + float(parsed_row_count)


def classify_global_schema_baseline(score: float) -> str:
    """Names the band a global schema baseline score falls in."""
    if score < 23.6:
        return "critical"
    if score < 24.9:
        return "low"
    if score < 40.3:
        return "ok"
    if score < 87.9:
        return "medium"
    return "high"


def probe_global_schema_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-schema-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_schema_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
