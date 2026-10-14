"""Global shadow adjustments: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.record_item.legacy_shadow_record import classify_legacy_shadow_record
from acme_data.domains.mlops.shadow.record_item.rolling_shadow_assignment import RollingShadowAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalShadowAdjustmentStatus(StrEnum):
    """Where a global shadow adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalShadowAdjustment:
    """One global shadow adjustment, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    reviewer: str
    name: str
    checksum: str
    threshold: float
    status: GlobalShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalShadowAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalShadowAdjustmentStatus) -> bool:
        match self.status:
            case GlobalShadowAdjustmentStatus.NEW:
                match next_:
                    case GlobalShadowAdjustmentStatus.RUNNING | GlobalShadowAdjustmentStatus.FAILED:
                        return True
                return False
            case GlobalShadowAdjustmentStatus.QUEUED:
                return next_ == GlobalShadowAdjustmentStatus.RUNNING or next_ == GlobalShadowAdjustmentStatus.DONE
            case GlobalShadowAdjustmentStatus.RUNNING:
                return next_ == GlobalShadowAdjustmentStatus.DONE
            case GlobalShadowAdjustmentStatus.DONE:
                return next_ == GlobalShadowAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: GlobalShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(self.threshold - float(self.row_count), 2)

    def copy(self) -> GlobalShadowAdjustment:
        return GlobalShadowAdjustment(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            reviewer=self.reviewer,
            name=self.name,
            checksum=self.checksum,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_shadow_adjustment(code: str, label: str) -> GlobalShadowAdjustment:
    """Starts a global shadow adjustment in status new."""
    return GlobalShadowAdjustment(
        code=code,
        label=label,
        row_count=0,
        reviewer="",
        name="",
        checksum="",
        threshold=0.0,
        status=GlobalShadowAdjustmentStatus.NEW,
    )


class GlobalShadowAdjustmentRule(Protocol):
    """A rule a global shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalShadowAdjustment) -> list[str]: ...


@dataclass
class GlobalShadowAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalShadowAdjustmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class GlobalShadowAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalShadowAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowAdjustmentReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowAdjustmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalShadowAdjustment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalShadowAdjustmentValidator:
    """Runs every rule of a global shadow adjustment."""

    rules: list[GlobalShadowAdjustmentRule]

    def validate(self, item: GlobalShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_shadow_adjustment_validator() -> GlobalShadowAdjustmentValidator:
    return GlobalShadowAdjustmentValidator(
        rules=[GlobalShadowAdjustmentCodePrefixRule(prefix="OPS"), GlobalShadowAdjustmentThresholdRangeRule(min=10.0, max=845.9), GlobalShadowAdjustmentRequiredLabelRule(message="global shadow adjustment needs an entry"), GlobalShadowAdjustmentCodeLengthRule(max_length=1000), GlobalShadowAdjustmentReviewerLengthRule(max_length=16), GlobalShadowAdjustmentRowCountRangeRule(min=16, max=3600)],
    )


class GlobalShadowAdjustmentStore(Protocol):
    """Keeps global shadow adjustments by code."""

    def find(self, code: str) -> GlobalShadowAdjustment | None: ...

    def save(self, item: GlobalShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalShadowAdjustment]: ...


@dataclass
class MemoryGlobalShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> GlobalShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalShadowAdjustment) -> None:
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

    def list(self) -> list[GlobalShadowAdjustment]:
        out: list[GlobalShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_shadow_adjustment_store() -> GlobalShadowAdjustmentStore:
    return MemoryGlobalShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedGlobalShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalShadowAdjustmentStore
    entries: dict[str, GlobalShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalShadowAdjustment]:
        return self.inner.list()


def new_cached_global_shadow_adjustment_store(
    inner: MemoryGlobalShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalShadowAdjustmentStore:
    return CachedGlobalShadowAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalShadowAdjustmentQuery:
    """Selects global shadow adjustments. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalShadowAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalShadowAdjustment]) -> list[GlobalShadowAdjustment]:
        matched: list[GlobalShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_shadow_adjustments(
    store: GlobalShadowAdjustmentStore,
    query: GlobalShadowAdjustmentQuery,
) -> list[GlobalShadowAdjustment]:
    return query.apply(store.list())


class GlobalShadowAdjustmentStep(Protocol):
    """One step of the global shadow adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float: ...


@dataclass
class FlaggedGlobalShadowAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelGlobalShadowAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalShadowAdjustmentRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentGlobalShadowAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalShadowAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalShadowAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalShadowAdjustmentEngine:
    """Runs the global shadow adjustment steps in order and keeps a trace of each."""

    steps: list[GlobalShadowAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalShadowAdjustment) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[GlobalShadowAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_shadow_adjustment_engine(flags: Registry) -> GlobalShadowAdjustmentEngine:
    return GlobalShadowAdjustmentEngine(
        steps=[FlaggedGlobalShadowAdjustmentAdjuster(flags=flags, flag="global-shadow-adjustment-default", percent=6.7), LabelGlobalShadowAdjustmentAdjuster(factors={"central": 0.91, "south": 0.83, "east": 1.38}), GlobalShadowAdjustmentRowCountOffsetAdjuster(weight=1.31), PercentGlobalShadowAdjustmentAdjuster(percent=21.0), RoundingGlobalShadowAdjustmentAdjuster(step=0.1)],
        trace=[],
        floor=1.3,
        ceiling=75263.2,
    )


@dataclass
class GlobalShadowAdjustmentView:
    """How screens and exports show a global shadow adjustment."""

    code: str
    label_text: str
    row_count: str
    reviewer: str
    name: str
    checksum: str
    threshold: str
    status_label: str


def to_global_shadow_adjustment_view(item: GlobalShadowAdjustment) -> GlobalShadowAdjustmentView:
    return GlobalShadowAdjustmentView(
        code=item.code,
        label_text=item.label,
        row_count=str(item.row_count),
        reviewer=item.reviewer,
        name=truncate(item.name, 64),
        checksum=truncate(item.checksum, 80),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_shadow_adjustment_views(items: list[GlobalShadowAdjustment]) -> list[GlobalShadowAdjustmentView]:
    views: list[GlobalShadowAdjustmentView] = []
    for item in items:
        views.append(to_global_shadow_adjustment_view(item))
    return views


def sum_global_shadow_adjustment_view(view: GlobalShadowAdjustmentView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + parsed_threshold


def classify_global_shadow_adjustment(score: float) -> str:
    """Names the band a global shadow adjustment score falls in."""
    if score < 22.4:
        return "minimal"
    if score < 46.4:
        return "elevated"
    if score < 63.2:
        return "critical"
    return "low"


def global_shadow_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41305.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41305.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_shadow_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_rolling_shadow_assignments_for_adjustment(items: list[RollingShadowAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_global_shadow_adjustments_from_assignment(
    items: list[RollingShadowAssignment],
) -> list[GlobalShadowAdjustment]:
    out: list[GlobalShadowAdjustment] = []
    for item in items:
        derived = new_global_shadow_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_global_shadow_adjustment(item: GlobalShadowAdjustment) -> str:
    return classify_legacy_shadow_record(item.projected_load())
