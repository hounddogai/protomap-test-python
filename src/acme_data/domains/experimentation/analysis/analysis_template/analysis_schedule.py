"""Analysis schedules: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisScheduleStatus(StrEnum):
    """Where a analysis schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AnalysisSchedule:
    """A analysis schedule. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    batch_size: int
    null_ratio: float
    notes: str
    reviewer: str
    limit: int
    status: AnalysisScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AnalysisScheduleStatus) -> bool:
        match self.status:
            case AnalysisScheduleStatus.PROPOSED:
                match next_:
                    case AnalysisScheduleStatus.APPROVED | AnalysisScheduleStatus.WITHDRAWN:
                        return True
                return False
            case AnalysisScheduleStatus.APPROVED:
                return next_ == AnalysisScheduleStatus.REJECTED
            case AnalysisScheduleStatus.REJECTED:
                match next_:
                    case AnalysisScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.limit) - float(self.batch_size), 2)

    def copy(self) -> AnalysisSchedule:
        return AnalysisSchedule(
            code=self.code,
            label=self.label,
            visible=self.visible,
            batch_size=self.batch_size,
            null_ratio=self.null_ratio,
            notes=self.notes,
            reviewer=self.reviewer,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_schedule(code: str, label: str) -> AnalysisSchedule:
    """Starts a analysis schedule in status proposed."""
    return AnalysisSchedule(
        code=code,
        label=label,
        visible=False,
        batch_size=0,
        null_ratio=0.0,
        notes="",
        reviewer="",
        limit=0,
        status=AnalysisScheduleStatus.PROPOSED,
    )


class AnalysisScheduleRule(Protocol):
    """A rule a analysis schedule must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisSchedule) -> list[str]: ...


@dataclass
class AnalysisScheduleRequiredReviewerRule:
    message: str

    def check(self, item: AnalysisSchedule) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisScheduleReviewerLengthRule:
    max_length: int

    def check(self, item: AnalysisSchedule) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisScheduleVisibleGuardRule:
    limit: int

    def check(self, item: AnalysisSchedule) -> list[str]:
        if item.visible and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while visible"]
        return []


@dataclass
class AnalysisScheduleAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: AnalysisSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is not allowed"]
        return []


@dataclass
class AnalysisScheduleLabelLengthRule:
    max_length: int

    def check(self, item: AnalysisSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisScheduleRequiredLabelRule:
    message: str

    def check(self, item: AnalysisSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisScheduleValidator:
    """Runs every rule of a analysis schedule."""

    rules: list[AnalysisScheduleRule]

    def validate(self, item: AnalysisSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_schedule_validator() -> AnalysisScheduleValidator:
    return AnalysisScheduleValidator(
        rules=[AnalysisScheduleRequiredReviewerRule(message="analysis schedule needs a value"), AnalysisScheduleReviewerLengthRule(max_length=86400), AnalysisScheduleVisibleGuardRule(limit=64), AnalysisScheduleAllowedReviewerRule(allowed=["global", "pending"]), AnalysisScheduleLabelLengthRule(max_length=3600), AnalysisScheduleRequiredLabelRule(message="analysis schedule needs an entry")],
    )


class AnalysisScheduleStore(Protocol):
    """Keeps analysis schedules by code."""

    def find(self, code: str) -> AnalysisSchedule | None: ...

    def save(self, item: AnalysisSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisSchedule]: ...


@dataclass
class MemoryAnalysisScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisSchedule]
    order: list[str]

    def find(self, code: str) -> AnalysisSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisSchedule) -> None:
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

    def list(self) -> list[AnalysisSchedule]:
        out: list[AnalysisSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_schedule_store() -> AnalysisScheduleStore:
    return MemoryAnalysisScheduleStore(items={}, order=[])


@dataclass
class CachedAnalysisScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisScheduleStore
    entries: dict[str, AnalysisSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisSchedule]:
        return self.inner.list()


def new_cached_analysis_schedule_store(
    inner: MemoryAnalysisScheduleStore,
    ttl: int,
    clock: Clock,
) -> AnalysisScheduleStore:
    return CachedAnalysisScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisScheduleQuery:
    """Selects analysis schedules. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisSchedule]) -> list[AnalysisSchedule]:
        matched: list[AnalysisSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_schedules(store: AnalysisScheduleStore, query: AnalysisScheduleQuery) -> list[AnalysisSchedule]:
    return query.apply(store.list())


class AnalysisScheduleAdjuster(Protocol):
    """One step of the analysis schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisSchedule, value: float) -> float: ...


@dataclass
class TieredAnalysisScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAnalysisScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAnalysisScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AnalysisScheduleEngine:
    """Runs the analysis schedule steps in order and keeps a trace of each."""

    steps: list[AnalysisScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisSchedule) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_schedule_engine(flags: Registry) -> AnalysisScheduleEngine:
    return AnalysisScheduleEngine(
        steps=[TieredAnalysisScheduleAdjuster(bounds=[3042.0, 7571.0], rates=[1.1, 1.16]), FlaggedAnalysisScheduleAdjuster(flags=flags, flag="analysis-schedule-regional", percent=-5.3), CapAnalysisScheduleAdjuster(cap=38114.0)],
        trace=[],
        floor=1.2,
        ceiling=11041.6,
    )


@dataclass
class AnalysisScheduleReport:
    """Totals of analysis schedules by label."""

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


def build_analysis_schedule_report(
    title: str,
    items: list[AnalysisSchedule],
    clock: Clock,
) -> AnalysisScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisScheduleDesk:
    """Moves analysis schedules through their life cycle and keeps a journal of what it did."""

    store: AnalysisScheduleStore
    validator: AnalysisScheduleValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis schedule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_analysis_schedule_desk(store: AnalysisScheduleStore, clock: Clock, flags: Registry) -> AnalysisScheduleDesk:
    return AnalysisScheduleDesk(
        store=store,
        validator=default_analysis_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_schedule_engine(flags),
    )


def normalize_analysis_schedule_code(code: str) -> str:
    """Puts a analysis schedule code in its canonical AS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AS-"):
        return clean
    return f"AS-{clean.replace(' ', '-')}"


def analysis_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def analysis_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17491.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17491.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_analysis_schedule(score: float) -> str:
    """Names the band a analysis schedule score falls in."""
    if score < 13.2:
        return "ok"
    if score < 92.8:
        return "medium"
    if score < 93.8:
        return "low"
    if score < 96.9:
        return "high"
    return "critical"
