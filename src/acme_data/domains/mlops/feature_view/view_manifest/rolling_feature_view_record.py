"""Rolling feature view records: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingFeatureViewRecordStatus(StrEnum):
    """Where a rolling feature view record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingFeatureViewRecord:
    """The record of a rolling feature view record and its current status."""

    code: str
    label: str
    ceiling: float
    null_ratio: float
    reviewer: str
    description: str
    status: RollingFeatureViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingFeatureViewRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingFeatureViewRecordStatus) -> bool:
        match self.status:
            case RollingFeatureViewRecordStatus.PLANNED:
                match next_:
                    case RollingFeatureViewRecordStatus.COMPLETED | RollingFeatureViewRecordStatus.CANCELLED:
                        return True
                return False
            case RollingFeatureViewRecordStatus.SCHEDULED:
                match next_:
                    case RollingFeatureViewRecordStatus.IN_PROGRESS:
                        return True
                return False
            case RollingFeatureViewRecordStatus.IN_PROGRESS:
                return next_ == RollingFeatureViewRecordStatus.COMPLETED or next_ == RollingFeatureViewRecordStatus.CANCELLED
            case RollingFeatureViewRecordStatus.COMPLETED:
                match next_:
                    case RollingFeatureViewRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingFeatureViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling feature view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(self.ceiling + self.null_ratio, 2)

    def copy(self) -> RollingFeatureViewRecord:
        return RollingFeatureViewRecord(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_feature_view_record(code: str, label: str) -> RollingFeatureViewRecord:
    """Starts a rolling feature view record in status planned."""
    return RollingFeatureViewRecord(
        code=code,
        label=label,
        ceiling=0.0,
        null_ratio=0.0,
        reviewer="",
        description="",
        status=RollingFeatureViewRecordStatus.PLANNED,
    )


class RollingFeatureViewRecordRule(Protocol):
    """A rule a rolling feature view record must pass. Check returns its problems, or none."""

    def check(self, item: RollingFeatureViewRecord) -> list[str]: ...


@dataclass
class RollingFeatureViewRecordCodeLengthRule:
    max_length: int

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingFeatureViewRecordRequiredLabelRule:
    message: str

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingFeatureViewRecordCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RollingFeatureViewRecordDescriptionLengthRule:
    max_length: int

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingFeatureViewRecordAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is out of range"]
        return []


@dataclass
class RollingFeatureViewRecordNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingFeatureViewRecord) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class RollingFeatureViewRecordValidator:
    """Runs every rule of a rolling feature view record."""

    rules: list[RollingFeatureViewRecordRule]

    def validate(self, item: RollingFeatureViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingFeatureViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingFeatureViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_feature_view_record_validator() -> RollingFeatureViewRecordValidator:
    return RollingFeatureViewRecordValidator(
        rules=[RollingFeatureViewRecordCodeLengthRule(max_length=120), RollingFeatureViewRecordRequiredLabelRule(message="rolling feature view record needs an entry"), RollingFeatureViewRecordCeilingRangeRule(min=7.3, max=1383.3), RollingFeatureViewRecordDescriptionLengthRule(max_length=120), RollingFeatureViewRecordAllowedReviewerRule(allowed=[]), RollingFeatureViewRecordNullRatioRangeRule(min=5.9, max=4124.6)],
    )


class RollingFeatureViewRecordStore(Protocol):
    """Keeps rolling feature view records by code."""

    def find(self, code: str) -> RollingFeatureViewRecord | None: ...

    def save(self, item: RollingFeatureViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingFeatureViewRecord]: ...


@dataclass
class MemoryRollingFeatureViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingFeatureViewRecord]
    order: list[str]

    def find(self, code: str) -> RollingFeatureViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingFeatureViewRecord) -> None:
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

    def list(self) -> list[RollingFeatureViewRecord]:
        out: list[RollingFeatureViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_feature_view_record_store() -> RollingFeatureViewRecordStore:
    return MemoryRollingFeatureViewRecordStore(items={}, order=[])


@dataclass
class CachedRollingFeatureViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingFeatureViewRecordStore
    entries: dict[str, RollingFeatureViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingFeatureViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingFeatureViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingFeatureViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingFeatureViewRecord]:
        return self.inner.list()


def new_cached_rolling_feature_view_record_store(
    inner: MemoryRollingFeatureViewRecordStore,
    ttl: int,
    clock: Clock,
) -> RollingFeatureViewRecordStore:
    return CachedRollingFeatureViewRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingFeatureViewRecordQuery:
    """Selects rolling feature view records. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingFeatureViewRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingFeatureViewRecord]) -> list[RollingFeatureViewRecord]:
        matched: list[RollingFeatureViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_feature_view_records(
    store: RollingFeatureViewRecordStore,
    query: RollingFeatureViewRecordQuery,
) -> list[RollingFeatureViewRecord]:
    return query.apply(store.list())


class RollingFeatureViewRecordFactor(Protocol):
    """One step of the rolling feature view record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingFeatureViewRecord, value: float) -> float: ...


@dataclass
class CapRollingFeatureViewRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingFeatureViewRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelRollingFeatureViewRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingFeatureViewRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingFeatureViewRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingFeatureViewRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingFeatureViewRecordEngine:
    """Runs the rolling feature view record steps in order and keeps a trace of each."""

    steps: list[RollingFeatureViewRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingFeatureViewRecord) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingFeatureViewRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_feature_view_record_engine() -> RollingFeatureViewRecordEngine:
    return RollingFeatureViewRecordEngine(
        steps=[CapRollingFeatureViewRecordAdjuster(cap=17858.0), LabelRollingFeatureViewRecordAdjuster(factors={"east": 1.03}), PercentRollingFeatureViewRecordAdjuster(percent=-13.5)],
        trace=[],
        floor=4.4,
        ceiling=4250.9,
    )


@dataclass
class RollingFeatureViewRecordView:
    """How screens and exports show a rolling feature view record."""

    code: str
    label: str
    ceiling: str
    null_ratio: str
    reviewer_text: str
    description: str
    status_label: str


def to_rolling_feature_view_record_view(item: RollingFeatureViewRecord) -> RollingFeatureViewRecordView:
    return RollingFeatureViewRecordView(
        code=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        reviewer_text=truncate(item.reviewer, 80),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_feature_view_record_views(
    items: list[RollingFeatureViewRecord],
) -> list[RollingFeatureViewRecordView]:
    views: list[RollingFeatureViewRecordView] = []
    for item in items:
        views.append(to_rolling_feature_view_record_view(item))
    return views


def sum_rolling_feature_view_record_view(view: RollingFeatureViewRecordView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_ceiling + parsed_null_ratio


@dataclass
class RollingFeatureViewRecordReport:
    """Totals of rolling feature view records by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rolling_feature_view_record_report(
    title: str,
    items: list[RollingFeatureViewRecord],
    clock: Clock,
) -> RollingFeatureViewRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingFeatureViewRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_feature_view_record(score: float) -> str:
    """Names the band a rolling feature view record score falls in."""
    if score < 3.1:
        return "minimal"
    if score < 71.0:
        return "elevated"
    if score < 85.3:
        return "medium"
    return "critical"


def normalize_rolling_feature_view_record_code(code: str) -> str:
    """Puts a rolling feature view record code in its canonical RFVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RFVR-"):
        return clean
    return f"RFVR-{clean.replace(' ', '-')}"


def rolling_feature_view_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19264.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19264.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_feature_view_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
