"""Manual tag policy adjustments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualTagPolicyAdjustmentStatus(StrEnum):
    """Where a manual tag policy adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualTagPolicyAdjustment:
    """A manual tag policy adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    drift: float
    schema_version: int
    ceiling: float
    active: bool
    capacity: int
    window_days: int
    freshness_hours: int
    starts_at: int
    status: ManualTagPolicyAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyAdjustmentStatus) -> bool:
        match self.status:
            case ManualTagPolicyAdjustmentStatus.PLANNED:
                match next_:
                    case ManualTagPolicyAdjustmentStatus.CANCELLED:
                        return True
                return False
            case ManualTagPolicyAdjustmentStatus.SCHEDULED:
                return next_ == ManualTagPolicyAdjustmentStatus.IN_PROGRESS
            case ManualTagPolicyAdjustmentStatus.IN_PROGRESS:
                return next_ == ManualTagPolicyAdjustmentStatus.CANCELLED
            case ManualTagPolicyAdjustmentStatus.COMPLETED:
                return next_ == ManualTagPolicyAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: ManualTagPolicyAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.capacity), 2)

    def copy(self) -> ManualTagPolicyAdjustment:
        return ManualTagPolicyAdjustment(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            active=self.active,
            capacity=self.capacity,
            window_days=self.window_days,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_tag_policy_adjustment(code: str, name: str) -> ManualTagPolicyAdjustment:
    """Starts a manual tag policy adjustment in status planned."""
    return ManualTagPolicyAdjustment(
        code=code,
        name=name,
        bytes_scanned=0,
        drift=0.0,
        schema_version=0,
        ceiling=0.0,
        active=False,
        capacity=0,
        window_days=0,
        freshness_hours=0,
        starts_at=0,
        status=ManualTagPolicyAdjustmentStatus.PLANNED,
    )


class ManualTagPolicyAdjustmentRule(Protocol):
    """A rule a manual tag policy adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]: ...


@dataclass
class ManualTagPolicyAdjustmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTagPolicyAdjustmentActiveGuardRule:
    limit: int

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        if item.active and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualTagPolicyAdjustmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ManualTagPolicyAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyAdjustmentRequiredNameRule:
    message: str

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyAdjustmentValidator:
    """Runs every rule of a manual tag policy adjustment."""

    rules: list[ManualTagPolicyAdjustmentRule]

    def validate(self, item: ManualTagPolicyAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTagPolicyAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_adjustment_validator() -> ManualTagPolicyAdjustmentValidator:
    return ManualTagPolicyAdjustmentValidator(
        rules=[ManualTagPolicyAdjustmentDriftRangeRule(min=8.5, max=3399.8), ManualTagPolicyAdjustmentActiveGuardRule(limit=120), ManualTagPolicyAdjustmentBytesScannedRangeRule(min=86400, max=86400), ManualTagPolicyAdjustmentCodeLengthRule(max_length=32), ManualTagPolicyAdjustmentRequiredNameRule(message="manual tag policy adjustment needs a value"), ManualTagPolicyAdjustmentNameLengthRule(max_length=86400)],
    )


class ManualTagPolicyAdjustmentStore(Protocol):
    """Keeps manual tag policy adjustments by code."""

    def find(self, code: str) -> ManualTagPolicyAdjustment | None: ...

    def save(self, item: ManualTagPolicyAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTagPolicyAdjustment]: ...


@dataclass
class MemoryManualTagPolicyAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTagPolicyAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualTagPolicyAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTagPolicyAdjustment) -> None:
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

    def list(self) -> list[ManualTagPolicyAdjustment]:
        out: list[ManualTagPolicyAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_tag_policy_adjustment_store() -> ManualTagPolicyAdjustmentStore:
    return MemoryManualTagPolicyAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualTagPolicyAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTagPolicyAdjustmentStore
    entries: dict[str, ManualTagPolicyAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTagPolicyAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTagPolicyAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTagPolicyAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTagPolicyAdjustment]:
        return self.inner.list()


def new_cached_manual_tag_policy_adjustment_store(
    inner: MemoryManualTagPolicyAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualTagPolicyAdjustmentStore:
    return CachedManualTagPolicyAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTagPolicyAdjustmentQuery:
    """Selects manual tag policy adjustments. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTagPolicyAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTagPolicyAdjustment]) -> list[ManualTagPolicyAdjustment]:
        matched: list[ManualTagPolicyAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_tag_policy_adjustments(
    store: ManualTagPolicyAdjustmentStore,
    query: ManualTagPolicyAdjustmentQuery,
) -> list[ManualTagPolicyAdjustment]:
    return query.apply(store.list())


class ManualTagPolicyAdjustmentFactor(Protocol):
    """One step of the manual tag policy adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float: ...


@dataclass
class NameManualTagPolicyAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualTagPolicyAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualTagPolicyAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualTagPolicyAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualTagPolicyAdjustmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ManualTagPolicyAdjustment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class ManualTagPolicyAdjustmentEngine:
    """Runs the manual tag policy adjustment steps in order and keeps a trace of each."""

    steps: list[ManualTagPolicyAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualTagPolicyAdjustment) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ManualTagPolicyAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_tag_policy_adjustment_engine() -> ManualTagPolicyAdjustmentEngine:
    return ManualTagPolicyAdjustmentEngine(
        steps=[NameManualTagPolicyAdjustmentAdjuster(factors={"west": 0.89}), MinimumManualTagPolicyAdjustmentAdjuster(minimum=26.6), PercentManualTagPolicyAdjustmentAdjuster(percent=-13.7), CapManualTagPolicyAdjustmentAdjuster(cap=47445.0), ManualTagPolicyAdjustmentWindowDaysOffsetAdjuster(weight=1.15)],
        trace=[],
        floor=3.9,
        ceiling=55925.8,
    )


@dataclass
class ManualTagPolicyAdjustmentView:
    """How screens and exports show a manual tag policy adjustment."""

    code: str
    name: str
    bytes_scanned_text: str
    drift_text: str
    schema_version: str
    ceiling_text: str
    active: str
    capacity: str
    window_days: str
    freshness_hours: str
    starts_at: str
    status_label: str


def to_manual_tag_policy_adjustment_view(item: ManualTagPolicyAdjustment) -> ManualTagPolicyAdjustmentView:
    return ManualTagPolicyAdjustmentView(
        code=item.code,
        name=truncate(item.name, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        drift_text=format(item.drift, ".2f"),
        schema_version=str(item.schema_version),
        ceiling_text=format(item.ceiling, ".2f"),
        active=f"{item.active}",
        capacity=str(item.capacity),
        window_days=str(item.window_days),
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_tag_policy_adjustment_views(
    items: list[ManualTagPolicyAdjustment],
) -> list[ManualTagPolicyAdjustmentView]:
    views: list[ManualTagPolicyAdjustmentView] = []
    for item in items:
        views.append(to_manual_tag_policy_adjustment_view(item))
    return views


def sum_manual_tag_policy_adjustment_view(view: ManualTagPolicyAdjustmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_drift = float(view.drift_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_bytes_scanned) + parsed_drift + float(parsed_schema_version)


@dataclass
class ManualTagPolicyAdjustmentReport:
    """Totals of manual tag policy adjustments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_manual_tag_policy_adjustment_report(
    title: str,
    items: list[ManualTagPolicyAdjustment],
    clock: Clock,
) -> ManualTagPolicyAdjustmentReport:
    groups: dict[str, list[ManualTagPolicyAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualTagPolicyAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ManualTagPolicyAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_tag_policy_adjustment_code(code: str) -> str:
    """Puts a manual tag policy adjustment code in its canonical MTPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MTPA-"):
        return clean
    return f"MTPA-{clean.replace(' ', '-')}"


def manual_tag_policy_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_tag_policy_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-tag-policy-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_tag_policy_adjustment(score: float) -> str:
    """Names the band a manual tag policy adjustment score falls in."""
    if score < 6.4:
        return "minimal"
    if score < 13.4:
        return "low"
    if score < 44.4:
        return "medium"
    if score < 65.3:
        return "ok"
    return "elevated"
