"""Lenient mapping groups: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.threshold.fallback_connector_threshold import (
    FallbackConnectorThreshold,
    fallback_connector_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientMappingGroupStatus(StrEnum):
    """Where a lenient mapping group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientMappingGroup:
    """One lenient mapping group, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    job_id: str
    ceiling: float
    description: str
    contact_email: str
    external_ref: str
    row_count: int
    pinned: bool
    status: LenientMappingGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMappingGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientMappingGroupStatus) -> bool:
        match self.status:
            case LenientMappingGroupStatus.PROPOSED:
                return next_ == LenientMappingGroupStatus.APPROVED
            case LenientMappingGroupStatus.APPROVED:
                return next_ == LenientMappingGroupStatus.WITHDRAWN
            case LenientMappingGroupStatus.REJECTED:
                return next_ == LenientMappingGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientMappingGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient mapping group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient mapping group'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) - self.ceiling, 2)

    def copy(self) -> LenientMappingGroup:
        return LenientMappingGroup(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            job_id=self.job_id,
            ceiling=self.ceiling,
            description=self.description,
            contact_email=self.contact_email,
            external_ref=self.external_ref,
            row_count=self.row_count,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_mapping_group(code: str, label: str) -> LenientMappingGroup:
    """Starts a lenient mapping group in status proposed."""
    return LenientMappingGroup(
        code=code,
        label=label,
        window_days=0,
        job_id="",
        ceiling=0.0,
        description="",
        contact_email="",
        external_ref="",
        row_count=0,
        pinned=False,
        status=LenientMappingGroupStatus.PROPOSED,
    )


class LenientMappingGroupRule(Protocol):
    """A rule a lenient mapping group must pass. Check returns its problems, or none."""

    def check(self, item: LenientMappingGroup) -> list[str]: ...


@dataclass
class LenientMappingGroupLabelLengthRule:
    max_length: int

    def check(self, item: LenientMappingGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMappingGroupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientMappingGroup) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class LenientMappingGroupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientMappingGroup) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientMappingGroupJobIdLengthRule:
    max_length: int

    def check(self, item: LenientMappingGroup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMappingGroupRequiredLabelRule:
    message: str

    def check(self, item: LenientMappingGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMappingGroupValidator:
    """Runs every rule of a lenient mapping group."""

    rules: list[LenientMappingGroupRule]

    def validate(self, item: LenientMappingGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMappingGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMappingGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_mapping_group_validator() -> LenientMappingGroupValidator:
    return LenientMappingGroupValidator(
        rules=[LenientMappingGroupLabelLengthRule(max_length=32), LenientMappingGroupWindowDaysRangeRule(min=64, max=1000), LenientMappingGroupRowCountRangeRule(min=1000, max=86400), LenientMappingGroupJobIdLengthRule(max_length=16), LenientMappingGroupRequiredLabelRule(message="lenient mapping group needs an entry")],
    )


class LenientMappingGroupStore(Protocol):
    """Keeps lenient mapping groups by code."""

    def find(self, code: str) -> LenientMappingGroup | None: ...

    def save(self, item: LenientMappingGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMappingGroup]: ...


@dataclass
class MemoryLenientMappingGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMappingGroup]
    order: list[str]

    def find(self, code: str) -> LenientMappingGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMappingGroup) -> None:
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

    def list(self) -> list[LenientMappingGroup]:
        out: list[LenientMappingGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_mapping_group_store() -> LenientMappingGroupStore:
    return MemoryLenientMappingGroupStore(items={}, order=[])


@dataclass
class CachedLenientMappingGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMappingGroupStore
    entries: dict[str, LenientMappingGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMappingGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMappingGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMappingGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMappingGroup]:
        return self.inner.list()


def new_cached_lenient_mapping_group_store(
    inner: MemoryLenientMappingGroupStore,
    ttl: int,
    clock: Clock,
) -> LenientMappingGroupStore:
    return CachedLenientMappingGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMappingGroupQuery:
    """Selects lenient mapping groups. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMappingGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMappingGroup]) -> list[LenientMappingGroup]:
        matched: list[LenientMappingGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_mapping_groups(
    store: LenientMappingGroupStore,
    query: LenientMappingGroupQuery,
) -> list[LenientMappingGroup]:
    return query.apply(store.list())


class LenientMappingGroupFactor(Protocol):
    """One step of the lenient mapping group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMappingGroup, value: float) -> float: ...


@dataclass
class CapLenientMappingGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientMappingGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientMappingGroupWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: LenientMappingGroup, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class MinimumLenientMappingGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientMappingGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelLenientMappingGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientMappingGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientMappingGroupEngine:
    """Runs the lenient mapping group steps in order and keeps a trace of each."""

    steps: list[LenientMappingGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientMappingGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientMappingGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_mapping_group_engine() -> LenientMappingGroupEngine:
    return LenientMappingGroupEngine(
        steps=[CapLenientMappingGroupAdjuster(cap=48125.0), LenientMappingGroupWindowDaysOffsetAdjuster(weight=0.75), MinimumLenientMappingGroupAdjuster(minimum=8.4), LabelLenientMappingGroupAdjuster(factors={"central": 1.09, "south": 1.37, "retail": 0.87})],
        trace=[],
        floor=1.1,
        ceiling=78501.8,
    )


@dataclass
class LenientMappingGroupView:
    """How screens and exports show a lenient mapping group."""

    code: str
    label: str
    window_days: str
    job_id: str
    ceiling_text: str
    description: str
    contact_email_text: str
    external_ref_text: str
    row_count: str
    pinned: str
    status_label: str


def to_lenient_mapping_group_view(item: LenientMappingGroup) -> LenientMappingGroupView:
    return LenientMappingGroupView(
        code=item.code,
        label=item.label,
        window_days=str(item.window_days),
        job_id=truncate(item.job_id, 40),
        ceiling_text=format(item.ceiling, ".2f"),
        description=truncate(item.description, 80),
        contact_email_text=item.contact_email,
        external_ref_text=item.external_ref,
        row_count=str(item.row_count),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_mapping_group_views(items: list[LenientMappingGroup]) -> list[LenientMappingGroupView]:
    views: list[LenientMappingGroupView] = []
    for item in items:
        views.append(to_lenient_mapping_group_view(item))
    return views


def sum_lenient_mapping_group_view(view: LenientMappingGroupView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_window_days) + parsed_ceiling + float(parsed_row_count)


@dataclass
class LenientMappingGroupReport:
    """Totals of lenient mapping groups by label."""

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


def build_lenient_mapping_group_report(
    title: str,
    items: list[LenientMappingGroup],
    clock: Clock,
) -> LenientMappingGroupReport:
    groups: dict[str, list[LenientMappingGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientMappingGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LenientMappingGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientMappingGroupService:
    """Moves lenient mapping groups through their life cycle and keeps a journal of what it did."""

    store: LenientMappingGroupStore
    validator: LenientMappingGroupValidator
    clock: Clock
    journal: list[str]
    engine: LenientMappingGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient mapping group {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMappingGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient mapping group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMappingGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient mapping group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_mapping_group_service(store: LenientMappingGroupStore, clock: Clock) -> LenientMappingGroupService:
    return LenientMappingGroupService(
        store=store,
        validator=default_lenient_mapping_group_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_mapping_group_engine(),
    )


def classify_lenient_mapping_group(score: float) -> str:
    """Names the band a lenient mapping group score falls in."""
    if score < 25.1:
        return "watch"
    if score < 74.9:
        return "minimal"
    return "high"


def lenient_mapping_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_fallback_connector_thresholds_for_group(items: list[FallbackConnectorThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_lenient_mapping_groups_from_threshold(
    items: list[FallbackConnectorThreshold],
) -> list[LenientMappingGroup]:
    out: list[LenientMappingGroup] = []
    for item in items:
        derived = new_lenient_mapping_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_lenient_mapping_group(item: LenientMappingGroup) -> str:
    return fallback_connector_threshold_bucket(item.projected_exposure())
