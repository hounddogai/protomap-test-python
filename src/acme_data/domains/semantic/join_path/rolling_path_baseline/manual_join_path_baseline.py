"""Manual join path baselines: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_digest.default_dimension_preference import (
    DefaultDimensionPreference,
    default_dimension_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualJoinPathBaselineStatus(StrEnum):
    """Where a manual join path baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualJoinPathBaseline:
    """A manual join path baseline. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    schema_version: int
    quantity: int
    null_ratio: float
    weight: float
    region: str
    status: ManualJoinPathBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathBaselineStatus) -> bool:
        match self.status:
            case ManualJoinPathBaselineStatus.NEW:
                return next_ == ManualJoinPathBaselineStatus.QUEUED or next_ == ManualJoinPathBaselineStatus.DONE
            case ManualJoinPathBaselineStatus.QUEUED:
                return next_ == ManualJoinPathBaselineStatus.RUNNING or next_ == ManualJoinPathBaselineStatus.DONE
            case ManualJoinPathBaselineStatus.RUNNING:
                return next_ == ManualJoinPathBaselineStatus.DONE or next_ == ManualJoinPathBaselineStatus.FAILED
            case ManualJoinPathBaselineStatus.DONE:
                match next_:
                    case ManualJoinPathBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualJoinPathBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.row_count) + float(self.schema_version), 2)

    def copy(self) -> ManualJoinPathBaseline:
        return ManualJoinPathBaseline(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            schema_version=self.schema_version,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            weight=self.weight,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_join_path_baseline(code: str, label: str) -> ManualJoinPathBaseline:
    """Starts a manual join path baseline in status new."""
    return ManualJoinPathBaseline(
        code=code,
        label=label,
        row_count=0,
        schema_version=0,
        quantity=0,
        null_ratio=0.0,
        weight=0.0,
        region="",
        status=ManualJoinPathBaselineStatus.NEW,
    )


class ManualJoinPathBaselineRule(Protocol):
    """A rule a manual join path baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathBaseline) -> list[str]: ...


@dataclass
class ManualJoinPathBaselineRegionLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathBaseline) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathBaselineRequiredCodeRule:
    message: str

    def check(self, item: ManualJoinPathBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathBaselineRequiredRegionRule:
    message: str

    def check(self, item: ManualJoinPathBaseline) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathBaselineRequiredLabelRule:
    message: str

    def check(self, item: ManualJoinPathBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathBaselineValidator:
    """Runs every rule of a manual join path baseline."""

    rules: list[ManualJoinPathBaselineRule]

    def validate(self, item: ManualJoinPathBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualJoinPathBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_baseline_validator() -> ManualJoinPathBaselineValidator:
    return ManualJoinPathBaselineValidator(
        rules=[ManualJoinPathBaselineRegionLengthRule(max_length=80), ManualJoinPathBaselineRequiredCodeRule(message="manual join path baseline needs an entry"), ManualJoinPathBaselineLabelLengthRule(max_length=120), ManualJoinPathBaselineRequiredRegionRule(message="manual join path baseline needs this field"), ManualJoinPathBaselineRequiredLabelRule(message="manual join path baseline needs this field")],
    )


class ManualJoinPathBaselineStore(Protocol):
    """Keeps manual join path baselines by code."""

    def find(self, code: str) -> ManualJoinPathBaseline | None: ...

    def save(self, item: ManualJoinPathBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualJoinPathBaseline]: ...


@dataclass
class MemoryManualJoinPathBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualJoinPathBaseline]
    order: list[str]

    def find(self, code: str) -> ManualJoinPathBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualJoinPathBaseline) -> None:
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

    def list(self) -> list[ManualJoinPathBaseline]:
        out: list[ManualJoinPathBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_join_path_baseline_store() -> ManualJoinPathBaselineStore:
    return MemoryManualJoinPathBaselineStore(items={}, order=[])


@dataclass
class CachedManualJoinPathBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualJoinPathBaselineStore
    entries: dict[str, ManualJoinPathBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualJoinPathBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualJoinPathBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualJoinPathBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualJoinPathBaseline]:
        return self.inner.list()


def new_cached_manual_join_path_baseline_store(
    inner: MemoryManualJoinPathBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualJoinPathBaselineStore:
    return CachedManualJoinPathBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualJoinPathBaselineQuery:
    """Selects manual join path baselines. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualJoinPathBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualJoinPathBaseline]) -> list[ManualJoinPathBaseline]:
        matched: list[ManualJoinPathBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_join_path_baselines(
    store: ManualJoinPathBaselineStore,
    query: ManualJoinPathBaselineQuery,
) -> list[ManualJoinPathBaseline]:
    return query.apply(store.list())


class ManualJoinPathBaselineAdjuster(Protocol):
    """One step of the manual join path baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualJoinPathBaseline, value: float) -> float: ...


@dataclass
class RegionManualJoinPathBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualJoinPathBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualJoinPathBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualJoinPathBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualJoinPathBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualJoinPathBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualJoinPathBaselineEngine:
    """Runs the manual join path baseline steps in order and keeps a trace of each."""

    steps: list[ManualJoinPathBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualJoinPathBaseline) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualJoinPathBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_join_path_baseline_engine(flags: Registry) -> ManualJoinPathBaselineEngine:
    return ManualJoinPathBaselineEngine(
        steps=[RegionManualJoinPathBaselineAdjuster(factors={"east": 0.72}), FlaggedManualJoinPathBaselineAdjuster(flags=flags, flag="manual-join-path-baseline-global", percent=-9.8), PercentManualJoinPathBaselineAdjuster(percent=-3.6)],
        trace=[],
        floor=4.5,
        ceiling=61571.0,
    )


@dataclass
class ManualJoinPathBaselineView:
    """How screens and exports show a manual join path baseline."""

    code: str
    label: str
    row_count: str
    schema_version: str
    quantity: str
    null_ratio_text: str
    weight_text: str
    region_text: str
    status_label: str


def to_manual_join_path_baseline_view(item: ManualJoinPathBaseline) -> ManualJoinPathBaselineView:
    return ManualJoinPathBaselineView(
        code=item.code,
        label=item.label,
        row_count=str(item.row_count),
        schema_version=str(item.schema_version),
        quantity=str(item.quantity),
        null_ratio_text=format(item.null_ratio, ".2f"),
        weight_text=format(item.weight, ".2f"),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_manual_join_path_baseline_views(items: list[ManualJoinPathBaseline]) -> list[ManualJoinPathBaselineView]:
    views: list[ManualJoinPathBaselineView] = []
    for item in items:
        views.append(to_manual_join_path_baseline_view(item))
    return views


def sum_manual_join_path_baseline_view(view: ManualJoinPathBaselineView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_schema_version = int(view.schema_version)
    parsed_quantity = int(view.quantity)
    return float(parsed_row_count) + float(parsed_schema_version) + float(parsed_quantity)


@dataclass
class ManualJoinPathBaselineService:
    """Moves manual join path baselines through their life cycle and keeps a journal of what it did."""

    store: ManualJoinPathBaselineStore
    validator: ManualJoinPathBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ManualJoinPathBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualJoinPathBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualJoinPathBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual join path baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_manual_join_path_baseline_service(
    store: ManualJoinPathBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ManualJoinPathBaselineService:
    return ManualJoinPathBaselineService(
        store=store,
        validator=default_manual_join_path_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_join_path_baseline_engine(flags),
    )


def probe_manual_join_path_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-join-path-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_join_path_baseline(score: float) -> str:
    """Names the band a manual join path baseline score falls in."""
    if score < 1.2:
        return "low"
    if score < 22.3:
        return "ok"
    return "elevated"


def merge_manual_join_path_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_dimension_preferences_for_baseline(
    items: list[DefaultDimensionPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_join_path_baselines_from_preference(
    items: list[DefaultDimensionPreference],
) -> list[ManualJoinPathBaseline]:
    out: list[ManualJoinPathBaseline] = []
    for item in items:
        derived = new_manual_join_path_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_manual_join_path_baseline(item: ManualJoinPathBaseline) -> str:
    return default_dimension_preference_bucket(item.projected_volume())
