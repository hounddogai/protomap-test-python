"""Regional evaluation segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalEvaluationSegmentStatus(StrEnum):
    """Where a regional evaluation segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalEvaluationSegment:
    """A regional evaluation segment as the evaluation team keeps it."""

    code: str
    title: str
    model_id: str
    watermark: int
    currency: str
    archived: bool
    tags: list[str]
    pinned: bool
    status: RegionalEvaluationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalEvaluationSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalEvaluationSegmentStatus) -> bool:
        match self.status:
            case RegionalEvaluationSegmentStatus.NEW:
                return next_ == RegionalEvaluationSegmentStatus.DONE
            case RegionalEvaluationSegmentStatus.QUEUED:
                return next_ == RegionalEvaluationSegmentStatus.FAILED
            case RegionalEvaluationSegmentStatus.RUNNING:
                return next_ == RegionalEvaluationSegmentStatus.DONE
            case RegionalEvaluationSegmentStatus.DONE:
                match next_:
                    case RegionalEvaluationSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalEvaluationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional evaluation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> RegionalEvaluationSegment:
        return RegionalEvaluationSegment(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            watermark=self.watermark,
            currency=self.currency,
            archived=self.archived,
            tags=self.tags,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_evaluation_segment(code: str, title: str) -> RegionalEvaluationSegment:
    """Starts a regional evaluation segment in status new."""
    return RegionalEvaluationSegment(
        code=code,
        title=title,
        model_id="",
        watermark=0,
        currency="",
        archived=False,
        tags=[],
        pinned=False,
        status=RegionalEvaluationSegmentStatus.NEW,
    )


class RegionalEvaluationSegmentRule(Protocol):
    """A rule a regional evaluation segment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalEvaluationSegment) -> list[str]: ...


@dataclass
class RegionalEvaluationSegmentTitleLengthRule:
    max_length: int

    def check(self, item: RegionalEvaluationSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalEvaluationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: RegionalEvaluationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalEvaluationSegmentRequiredModelIdRule:
    message: str

    def check(self, item: RegionalEvaluationSegment) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalEvaluationSegmentValidator:
    """Runs every rule of a regional evaluation segment."""

    rules: list[RegionalEvaluationSegmentRule]

    def validate(self, item: RegionalEvaluationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalEvaluationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalEvaluationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_evaluation_segment_validator() -> RegionalEvaluationSegmentValidator:
    return RegionalEvaluationSegmentValidator(
        rules=[RegionalEvaluationSegmentTitleLengthRule(max_length=32), RegionalEvaluationSegmentCodePrefixRule(prefix="ACM"), RegionalEvaluationSegmentRequiredModelIdRule(message="regional evaluation segment needs a value")],
    )


class RegionalEvaluationSegmentStore(Protocol):
    """Keeps regional evaluation segments by code."""

    def find(self, code: str) -> RegionalEvaluationSegment | None: ...

    def save(self, item: RegionalEvaluationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalEvaluationSegment]: ...


@dataclass
class MemoryRegionalEvaluationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalEvaluationSegment]
    order: list[str]

    def find(self, code: str) -> RegionalEvaluationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalEvaluationSegment) -> None:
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

    def list(self) -> list[RegionalEvaluationSegment]:
        out: list[RegionalEvaluationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_evaluation_segment_store() -> RegionalEvaluationSegmentStore:
    return MemoryRegionalEvaluationSegmentStore(items={}, order=[])


@dataclass
class CachedRegionalEvaluationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalEvaluationSegmentStore
    entries: dict[str, RegionalEvaluationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalEvaluationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalEvaluationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalEvaluationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalEvaluationSegment]:
        return self.inner.list()


def new_cached_regional_evaluation_segment_store(
    inner: MemoryRegionalEvaluationSegmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalEvaluationSegmentStore:
    return CachedRegionalEvaluationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalEvaluationSegmentQuery:
    """Selects regional evaluation segments. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalEvaluationSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalEvaluationSegment]) -> list[RegionalEvaluationSegment]:
        matched: list[RegionalEvaluationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_evaluation_segments(
    store: RegionalEvaluationSegmentStore,
    query: RegionalEvaluationSegmentQuery,
) -> list[RegionalEvaluationSegment]:
    return query.apply(store.list())


class RegionalEvaluationSegmentModifier(Protocol):
    """One step of the regional evaluation segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalEvaluationSegment, value: float) -> float: ...


@dataclass
class TitleRegionalEvaluationSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalEvaluationSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalEvaluationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalEvaluationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalEvaluationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalEvaluationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalEvaluationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalEvaluationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalEvaluationSegmentEngine:
    """Runs the regional evaluation segment steps in order and keeps a trace of each."""

    steps: list[RegionalEvaluationSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalEvaluationSegment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalEvaluationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_evaluation_segment_engine(flags: Registry) -> RegionalEvaluationSegmentEngine:
    return RegionalEvaluationSegmentEngine(
        steps=[TitleRegionalEvaluationSegmentAdjuster(factors={"central": 1.17}), RoundingRegionalEvaluationSegmentAdjuster(step=0.5), FlaggedRegionalEvaluationSegmentAdjuster(flags=flags, flag="regional-evaluation-segment-regional", percent=-7.6), CapRegionalEvaluationSegmentAdjuster(cap=22923.0)],
        trace=[],
        floor=0.3,
        ceiling=8342.8,
    )


@dataclass
class RegionalEvaluationSegmentView:
    """How screens and exports show a regional evaluation segment."""

    code_text: str
    title: str
    model_id_text: str
    watermark: str
    currency_text: str
    archived_text: str
    pinned: str
    status_label: str


def to_regional_evaluation_segment_view(item: RegionalEvaluationSegment) -> RegionalEvaluationSegmentView:
    return RegionalEvaluationSegmentView(
        code_text=item.code,
        title=truncate(item.title, 64),
        model_id_text=item.model_id,
        watermark=str(item.watermark),
        currency_text=item.currency,
        archived_text=f"{item.archived}",
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_evaluation_segment_views(
    items: list[RegionalEvaluationSegment],
) -> list[RegionalEvaluationSegmentView]:
    views: list[RegionalEvaluationSegmentView] = []
    for item in items:
        views.append(to_regional_evaluation_segment_view(item))
    return views


def sum_regional_evaluation_segment_view(view: RegionalEvaluationSegmentView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


@dataclass
class RegionalEvaluationSegmentReport:
    """Totals of regional evaluation segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_regional_evaluation_segment_report(
    title: str,
    items: list[RegionalEvaluationSegment],
    clock: Clock,
) -> RegionalEvaluationSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalEvaluationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalEvaluationSegmentManager:
    """Moves regional evaluation segments through their life cycle and keeps a journal of what it did."""

    store: RegionalEvaluationSegmentStore
    validator: RegionalEvaluationSegmentValidator
    clock: Clock
    journal: list[str]
    engine: RegionalEvaluationSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalEvaluationSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalEvaluationSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation segment {code} not found")
        result = self.engine.price(item)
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


def new_regional_evaluation_segment_manager(
    store: RegionalEvaluationSegmentStore,
    clock: Clock,
    flags: Registry,
) -> RegionalEvaluationSegmentManager:
    return RegionalEvaluationSegmentManager(
        store=store,
        validator=default_regional_evaluation_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_evaluation_segment_engine(flags),
    )


def regional_evaluation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_regional_evaluation_segment_code(code: str) -> str:
    """Puts a regional evaluation segment code in its canonical RES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RES-"):
        return clean
    return f"RES-{clean.replace(' ', '-')}"


def regional_evaluation_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
