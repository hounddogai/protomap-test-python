"""Manual quarantine templates: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualQuarantineTemplateStatus(StrEnum):
    """Where a manual quarantine template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualQuarantineTemplate:
    """The record of a manual quarantine template and its current status."""

    code: str
    label: str
    created_at: int
    sequence: int
    schema_version: int
    timezone: str
    score: float
    discount: float
    status: ManualQuarantineTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantineTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantineTemplateStatus) -> bool:
        match self.status:
            case ManualQuarantineTemplateStatus.PLANNED:
                return next_ == ManualQuarantineTemplateStatus.IN_PROGRESS
            case ManualQuarantineTemplateStatus.SCHEDULED:
                match next_:
                    case ManualQuarantineTemplateStatus.IN_PROGRESS | ManualQuarantineTemplateStatus.CANCELLED:
                        return True
                return False
            case ManualQuarantineTemplateStatus.IN_PROGRESS:
                return next_ == ManualQuarantineTemplateStatus.COMPLETED or next_ == ManualQuarantineTemplateStatus.CANCELLED
            case ManualQuarantineTemplateStatus.COMPLETED:
                return next_ == ManualQuarantineTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: ManualQuarantineTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'manual quarantine template'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) + self.discount, 2)

    def copy(self) -> ManualQuarantineTemplate:
        return ManualQuarantineTemplate(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            sequence=self.sequence,
            schema_version=self.schema_version,
            timezone=self.timezone,
            score=self.score,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_quarantine_template(code: str, label: str) -> ManualQuarantineTemplate:
    """Starts a manual quarantine template in status planned."""
    return ManualQuarantineTemplate(
        code=code,
        label=label,
        created_at=0,
        sequence=0,
        schema_version=0,
        timezone="",
        score=0.0,
        discount=0.0,
        status=ManualQuarantineTemplateStatus.PLANNED,
    )


class ManualQuarantineTemplateStore(Protocol):
    """Keeps manual quarantine templates by code."""

    def find(self, code: str) -> ManualQuarantineTemplate | None: ...

    def save(self, item: ManualQuarantineTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQuarantineTemplate]: ...


@dataclass
class MemoryManualQuarantineTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQuarantineTemplate]
    order: list[str]

    def find(self, code: str) -> ManualQuarantineTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQuarantineTemplate) -> None:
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

    def list(self) -> list[ManualQuarantineTemplate]:
        out: list[ManualQuarantineTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_quarantine_template_store() -> ManualQuarantineTemplateStore:
    return MemoryManualQuarantineTemplateStore(items={}, order=[])


@dataclass
class CachedManualQuarantineTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQuarantineTemplateStore
    entries: dict[str, ManualQuarantineTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQuarantineTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQuarantineTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQuarantineTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQuarantineTemplate]:
        return self.inner.list()


def new_cached_manual_quarantine_template_store(
    inner: MemoryManualQuarantineTemplateStore,
    ttl: int,
    clock: Clock,
) -> ManualQuarantineTemplateStore:
    return CachedManualQuarantineTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQuarantineTemplateQuery:
    """Selects manual quarantine templates. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQuarantineTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQuarantineTemplate]) -> list[ManualQuarantineTemplate]:
        matched: list[ManualQuarantineTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_quarantine_templates(
    store: ManualQuarantineTemplateStore,
    query: ManualQuarantineTemplateQuery,
) -> list[ManualQuarantineTemplate]:
    return query.apply(store.list())


class ManualQuarantineTemplateFactor(Protocol):
    """One step of the manual quarantine template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float: ...


@dataclass
class CapManualQuarantineTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelManualQuarantineTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualQuarantineTemplateScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentManualQuarantineTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualQuarantineTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualQuarantineTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualQuarantineTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualQuarantineTemplateEngine:
    """Runs the manual quarantine template steps in order and keeps a trace of each."""

    steps: list[ManualQuarantineTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualQuarantineTemplate) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQuarantineTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_quarantine_template_engine(flags: Registry) -> ManualQuarantineTemplateEngine:
    return ManualQuarantineTemplateEngine(
        steps=[CapManualQuarantineTemplateAdjuster(cap=29141.0), LabelManualQuarantineTemplateAdjuster(factors={"east": 0.92}), ManualQuarantineTemplateScoreOffsetAdjuster(weight=0.98), PercentManualQuarantineTemplateAdjuster(percent=15.0), RoundingManualQuarantineTemplateAdjuster(step=0.1), FlaggedManualQuarantineTemplateAdjuster(flags=flags, flag="manual-quarantine-template-rolling", percent=5.7)],
        trace=[],
        floor=0.1,
        ceiling=63234.9,
    )


@dataclass
class ManualQuarantineTemplateReport:
    """Totals of manual quarantine templates by label."""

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


def build_manual_quarantine_template_report(
    title: str,
    items: list[ManualQuarantineTemplate],
    clock: Clock,
) -> ManualQuarantineTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualQuarantineTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_quarantine_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72327.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_quarantine_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-quarantine-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_quarantine_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
