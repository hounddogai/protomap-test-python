"""Pending partition plan notices: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPartitionPlanNoticeStatus(StrEnum):
    """Where a pending partition plan notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingPartitionPlanNotice:
    """A pending partition plan notice as the partition plan team keeps it."""

    code: str
    title: str
    rate: float
    visible: bool
    notes: str
    status: PendingPartitionPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPartitionPlanNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingPartitionPlanNoticeStatus) -> bool:
        match self.status:
            case PendingPartitionPlanNoticeStatus.CREATED:
                match next_:
                    case PendingPartitionPlanNoticeStatus.VALIDATED | PendingPartitionPlanNoticeStatus.RETIRED:
                        return True
                return False
            case PendingPartitionPlanNoticeStatus.VALIDATED:
                return next_ == PendingPartitionPlanNoticeStatus.PUBLISHED
            case PendingPartitionPlanNoticeStatus.PUBLISHED:
                match next_:
                    case PendingPartitionPlanNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingPartitionPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending partition plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> PendingPartitionPlanNotice:
        return PendingPartitionPlanNotice(
            code=self.code,
            title=self.title,
            rate=self.rate,
            visible=self.visible,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_partition_plan_notice(code: str, title: str) -> PendingPartitionPlanNotice:
    """Starts a pending partition plan notice in status created."""
    return PendingPartitionPlanNotice(
        code=code,
        title=title,
        rate=0.0,
        visible=False,
        notes="",
        status=PendingPartitionPlanNoticeStatus.CREATED,
    )


class PendingPartitionPlanNoticeRule(Protocol):
    """A rule a pending partition plan notice must pass. Check returns its problems, or none."""

    def check(self, item: PendingPartitionPlanNotice) -> list[str]: ...


@dataclass
class PendingPartitionPlanNoticeTitleLengthRule:
    max_length: int

    def check(self, item: PendingPartitionPlanNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPartitionPlanNoticeNotesLengthRule:
    max_length: int

    def check(self, item: PendingPartitionPlanNotice) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPartitionPlanNoticeCodeLengthRule:
    max_length: int

    def check(self, item: PendingPartitionPlanNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPartitionPlanNoticeRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingPartitionPlanNotice) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PendingPartitionPlanNoticeValidator:
    """Runs every rule of a pending partition plan notice."""

    rules: list[PendingPartitionPlanNoticeRule]

    def validate(self, item: PendingPartitionPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingPartitionPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPartitionPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_partition_plan_notice_validator() -> PendingPartitionPlanNoticeValidator:
    return PendingPartitionPlanNoticeValidator(
        rules=[PendingPartitionPlanNoticeTitleLengthRule(max_length=255), PendingPartitionPlanNoticeNotesLengthRule(max_length=120), PendingPartitionPlanNoticeCodeLengthRule(max_length=3600), PendingPartitionPlanNoticeRateRangeRule(min=4.1, max=1411.9)],
    )


class PendingPartitionPlanNoticeStore(Protocol):
    """Keeps pending partition plan notices by code."""

    def find(self, code: str) -> PendingPartitionPlanNotice | None: ...

    def save(self, item: PendingPartitionPlanNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPartitionPlanNotice]: ...


@dataclass
class MemoryPendingPartitionPlanNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPartitionPlanNotice]
    order: list[str]

    def find(self, code: str) -> PendingPartitionPlanNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPartitionPlanNotice) -> None:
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

    def list(self) -> list[PendingPartitionPlanNotice]:
        out: list[PendingPartitionPlanNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_partition_plan_notice_store() -> PendingPartitionPlanNoticeStore:
    return MemoryPendingPartitionPlanNoticeStore(items={}, order=[])


@dataclass
class CachedPendingPartitionPlanNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPartitionPlanNoticeStore
    entries: dict[str, PendingPartitionPlanNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPartitionPlanNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPartitionPlanNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPartitionPlanNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPartitionPlanNotice]:
        return self.inner.list()


def new_cached_pending_partition_plan_notice_store(
    inner: MemoryPendingPartitionPlanNoticeStore,
    ttl: int,
    clock: Clock,
) -> PendingPartitionPlanNoticeStore:
    return CachedPendingPartitionPlanNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPartitionPlanNoticeQuery:
    """Selects pending partition plan notices. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPartitionPlanNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPartitionPlanNotice]) -> list[PendingPartitionPlanNotice]:
        matched: list[PendingPartitionPlanNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_partition_plan_notices(
    store: PendingPartitionPlanNoticeStore,
    query: PendingPartitionPlanNoticeQuery,
) -> list[PendingPartitionPlanNotice]:
    return query.apply(store.list())


class PendingPartitionPlanNoticeAdjuster(Protocol):
    """One step of the pending partition plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingPartitionPlanNotice, value: float) -> float: ...


@dataclass
class FlaggedPendingPartitionPlanNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingPartitionPlanNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingPartitionPlanNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingPartitionPlanNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingPartitionPlanNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingPartitionPlanNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingPartitionPlanNoticeRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: PendingPartitionPlanNotice, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PendingPartitionPlanNoticeEngine:
    """Runs the pending partition plan notice steps in order and keeps a trace of each."""

    steps: list[PendingPartitionPlanNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingPartitionPlanNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingPartitionPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_partition_plan_notice_engine(flags: Registry) -> PendingPartitionPlanNoticeEngine:
    return PendingPartitionPlanNoticeEngine(
        steps=[FlaggedPendingPartitionPlanNoticeAdjuster(flags=flags, flag="pending-partition-plan-notice-batched", percent=5.2), CapPendingPartitionPlanNoticeAdjuster(cap=45919.0), PercentPendingPartitionPlanNoticeAdjuster(percent=12.1), PendingPartitionPlanNoticeRateOffsetAdjuster(weight=1.03)],
        trace=[],
        floor=4.6,
        ceiling=77322.5,
    )


@dataclass
class PendingPartitionPlanNoticeView:
    """How screens and exports show a pending partition plan notice."""

    code: str
    title_text: str
    rate_text: str
    visible_text: str
    notes: str
    status_label: str


def to_pending_partition_plan_notice_view(item: PendingPartitionPlanNotice) -> PendingPartitionPlanNoticeView:
    return PendingPartitionPlanNoticeView(
        code=item.code,
        title_text=item.title,
        rate_text=format(item.rate, ".2f"),
        visible_text=f"{item.visible}",
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_pending_partition_plan_notice_views(
    items: list[PendingPartitionPlanNotice],
) -> list[PendingPartitionPlanNoticeView]:
    views: list[PendingPartitionPlanNoticeView] = []
    for item in items:
        views.append(to_pending_partition_plan_notice_view(item))
    return views


def sum_pending_partition_plan_notice_view(view: PendingPartitionPlanNoticeView) -> float:
    parsed_rate = float(view.rate_text)
    return parsed_rate


@dataclass
class PendingPartitionPlanNoticeReport:
    """Totals of pending partition plan notices by title."""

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


def build_pending_partition_plan_notice_report(
    title: str,
    items: list[PendingPartitionPlanNotice],
    clock: Clock,
) -> PendingPartitionPlanNoticeReport:
    groups: dict[str, list[PendingPartitionPlanNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingPartitionPlanNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingPartitionPlanNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingPartitionPlanNoticeDesk:
    """Moves pending partition plan notices through their life cycle and keeps a journal of what it did."""

    store: PendingPartitionPlanNoticeStore
    validator: PendingPartitionPlanNoticeValidator
    clock: Clock
    journal: list[str]
    engine: PendingPartitionPlanNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPartitionPlanNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPartitionPlanNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan notice {code} not found")
        result = self.engine.price(item)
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


def new_pending_partition_plan_notice_desk(
    store: PendingPartitionPlanNoticeStore,
    clock: Clock,
    flags: Registry,
) -> PendingPartitionPlanNoticeDesk:
    return PendingPartitionPlanNoticeDesk(
        store=store,
        validator=default_pending_partition_plan_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_partition_plan_notice_engine(flags),
    )


def pending_partition_plan_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def pending_partition_plan_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
