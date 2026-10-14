"""Manual check run segments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCheckRunSegmentStatus(StrEnum):
    """Where a manual check run segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualCheckRunSegment:
    """A manual check run segment. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    budget: float
    locale: str
    active: bool
    job_id: str
    starts_at: int
    phone: str
    model_id: str
    watermark: int
    status: ManualCheckRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCheckRunSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualCheckRunSegmentStatus) -> bool:
        match self.status:
            case ManualCheckRunSegmentStatus.PROPOSED:
                return next_ == ManualCheckRunSegmentStatus.REJECTED
            case ManualCheckRunSegmentStatus.APPROVED:
                return next_ == ManualCheckRunSegmentStatus.WITHDRAWN
            case ManualCheckRunSegmentStatus.REJECTED:
                match next_:
                    case ManualCheckRunSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCheckRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual check run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.budget * float(self.starts_at), 2)

    def copy(self) -> ManualCheckRunSegment:
        return ManualCheckRunSegment(
            code=self.code,
            title=self.title,
            source=self.source,
            budget=self.budget,
            locale=self.locale,
            active=self.active,
            job_id=self.job_id,
            starts_at=self.starts_at,
            phone=self.phone,
            model_id=self.model_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_check_run_segment(code: str, title: str) -> ManualCheckRunSegment:
    """Starts a manual check run segment in status proposed."""
    return ManualCheckRunSegment(
        code=code,
        title=title,
        source="",
        budget=0.0,
        locale="",
        active=False,
        job_id="",
        starts_at=0,
        phone="",
        model_id="",
        watermark=0,
        status=ManualCheckRunSegmentStatus.PROPOSED,
    )


class ManualCheckRunSegmentRule(Protocol):
    """A rule a manual check run segment must pass. Check returns its problems, or none."""

    def check(self, item: ManualCheckRunSegment) -> list[str]: ...


@dataclass
class ManualCheckRunSegmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCheckRunSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCheckRunSegmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ManualCheckRunSegmentTitleLengthRule:
    max_length: int

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCheckRunSegmentLocaleLengthRule:
    max_length: int

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCheckRunSegmentRequiredTitleRule:
    message: str

    def check(self, item: ManualCheckRunSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCheckRunSegmentValidator:
    """Runs every rule of a manual check run segment."""

    rules: list[ManualCheckRunSegmentRule]

    def validate(self, item: ManualCheckRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCheckRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCheckRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_check_run_segment_validator() -> ManualCheckRunSegmentValidator:
    return ManualCheckRunSegmentValidator(
        rules=[ManualCheckRunSegmentStartsAtRangeRule(min=64, max=64), ManualCheckRunSegmentCodeLengthRule(max_length=16), ManualCheckRunSegmentBudgetRangeRule(min=1.9, max=2982.6), ManualCheckRunSegmentTitleLengthRule(max_length=16), ManualCheckRunSegmentLocaleLengthRule(max_length=32), ManualCheckRunSegmentRequiredTitleRule(message="manual check run segment needs this field")],
    )


class ManualCheckRunSegmentStore(Protocol):
    """Keeps manual check run segments by code."""

    def find(self, code: str) -> ManualCheckRunSegment | None: ...

    def save(self, item: ManualCheckRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCheckRunSegment]: ...


@dataclass
class MemoryManualCheckRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCheckRunSegment]
    order: list[str]

    def find(self, code: str) -> ManualCheckRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCheckRunSegment) -> None:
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

    def list(self) -> list[ManualCheckRunSegment]:
        out: list[ManualCheckRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_check_run_segment_store() -> ManualCheckRunSegmentStore:
    return MemoryManualCheckRunSegmentStore(items={}, order=[])


@dataclass
class CachedManualCheckRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCheckRunSegmentStore
    entries: dict[str, ManualCheckRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCheckRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCheckRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCheckRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCheckRunSegment]:
        return self.inner.list()


def new_cached_manual_check_run_segment_store(
    inner: MemoryManualCheckRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> ManualCheckRunSegmentStore:
    return CachedManualCheckRunSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCheckRunSegmentQuery:
    """Selects manual check run segments. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCheckRunSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCheckRunSegment]) -> list[ManualCheckRunSegment]:
        matched: list[ManualCheckRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_check_run_segments(
    store: ManualCheckRunSegmentStore,
    query: ManualCheckRunSegmentQuery,
) -> list[ManualCheckRunSegment]:
    return query.apply(store.list())


class ManualCheckRunSegmentStep(Protocol):
    """One step of the manual check run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCheckRunSegment, value: float) -> float: ...


@dataclass
class TieredManualCheckRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCheckRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualCheckRunSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCheckRunSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCheckRunSegmentStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ManualCheckRunSegment, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class ManualCheckRunSegmentEngine:
    """Runs the manual check run segment steps in order and keeps a trace of each."""

    steps: list[ManualCheckRunSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualCheckRunSegment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCheckRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_check_run_segment_engine() -> ManualCheckRunSegmentEngine:
    return ManualCheckRunSegmentEngine(
        steps=[TieredManualCheckRunSegmentAdjuster(bounds=[764.0, 5894.0, 6245.0], rates=[1.07, 1.13, 0.89]), PercentManualCheckRunSegmentAdjuster(percent=-0.3), ManualCheckRunSegmentStartsAtOffsetAdjuster(weight=1.1)],
        trace=[],
        floor=1.6,
        ceiling=43871.0,
    )


@dataclass
class ManualCheckRunSegmentView:
    """How screens and exports show a manual check run segment."""

    code: str
    title: str
    source: str
    budget_text: str
    locale_text: str
    active: str
    job_id_text: str
    starts_at: str
    phone_text: str
    model_id_text: str
    watermark_text: str
    status_label: str


def to_manual_check_run_segment_view(item: ManualCheckRunSegment) -> ManualCheckRunSegmentView:
    return ManualCheckRunSegmentView(
        code=item.code,
        title=item.title,
        source=truncate(item.source, 64),
        budget_text=format(item.budget, ".2f"),
        locale_text=item.locale,
        active=f"{item.active}",
        job_id_text=item.job_id,
        starts_at=str(item.starts_at),
        phone_text=item.phone,
        model_id_text=truncate(item.model_id, 80),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_manual_check_run_segment_views(items: list[ManualCheckRunSegment]) -> list[ManualCheckRunSegmentView]:
    views: list[ManualCheckRunSegmentView] = []
    for item in items:
        views.append(to_manual_check_run_segment_view(item))
    return views


def sum_manual_check_run_segment_view(view: ManualCheckRunSegmentView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_starts_at = int(view.starts_at)
    parsed_watermark = int(view.watermark_text)
    return parsed_budget + float(parsed_starts_at) + float(parsed_watermark)


@dataclass
class ManualCheckRunSegmentReport:
    """Totals of manual check run segments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_manual_check_run_segment_report(
    title: str,
    items: list[ManualCheckRunSegment],
    clock: Clock,
) -> ManualCheckRunSegmentReport:
    groups: dict[str, list[ManualCheckRunSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualCheckRunSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ManualCheckRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_check_run_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_check_run_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_check_run_segment_code(code: str) -> str:
    """Puts a manual check run segment code in its canonical MCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCRS-"):
        return clean
    return f"MCRS-{clean.replace(' ', '-')}"


def manual_check_run_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
