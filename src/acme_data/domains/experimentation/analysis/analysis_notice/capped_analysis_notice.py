"""Capped analysis notices: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAnalysisNoticeStatus(StrEnum):
    """Where a capped analysis notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedAnalysisNotice:
    """One capped analysis notice, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    accuracy: float
    ceiling: float
    minimum: float
    unit: str
    label: str
    feature_name: str
    segment: str
    status: CappedAnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisNoticeStatus) -> bool:
        match self.status:
            case CappedAnalysisNoticeStatus.NEW:
                match next_:
                    case CappedAnalysisNoticeStatus.RUNNING:
                        return True
                return False
            case CappedAnalysisNoticeStatus.QUEUED:
                match next_:
                    case CappedAnalysisNoticeStatus.RUNNING | CappedAnalysisNoticeStatus.FAILED:
                        return True
                return False
            case CappedAnalysisNoticeStatus.RUNNING:
                return next_ == CappedAnalysisNoticeStatus.DONE or next_ == CappedAnalysisNoticeStatus.FAILED
            case CappedAnalysisNoticeStatus.DONE:
                match next_:
                    case CappedAnalysisNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(self.minimum - self.ceiling, 2)

    def copy(self) -> CappedAnalysisNotice:
        return CappedAnalysisNotice(
            code=self.code,
            title=self.title,
            summary=self.summary,
            accuracy=self.accuracy,
            ceiling=self.ceiling,
            minimum=self.minimum,
            unit=self.unit,
            label=self.label,
            feature_name=self.feature_name,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_analysis_notice(code: str, title: str) -> CappedAnalysisNotice:
    """Starts a capped analysis notice in status new."""
    return CappedAnalysisNotice(
        code=code,
        title=title,
        summary="",
        accuracy=0.0,
        ceiling=0.0,
        minimum=0.0,
        unit="",
        label="",
        feature_name="",
        segment="",
        status=CappedAnalysisNoticeStatus.NEW,
    )


class CappedAnalysisNoticeRule(Protocol):
    """A rule a capped analysis notice must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisNotice) -> list[str]: ...


@dataclass
class CappedAnalysisNoticeAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CappedAnalysisNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is blocked"]
        return []


@dataclass
class CappedAnalysisNoticeRequiredSummaryRule:
    message: str

    def check(self, item: CappedAnalysisNotice) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisNoticeAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CappedAnalysisNotice) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisNoticeCodeLengthRule:
    max_length: int

    def check(self, item: CappedAnalysisNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAnalysisNoticeValidator:
    """Runs every rule of a capped analysis notice."""

    rules: list[CappedAnalysisNoticeRule]

    def validate(self, item: CappedAnalysisNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_notice_validator() -> CappedAnalysisNoticeValidator:
    return CappedAnalysisNoticeValidator(
        rules=[CappedAnalysisNoticeAllowedFeatureNameRule(allowed=[]), CappedAnalysisNoticeRequiredSummaryRule(message="capped analysis notice needs an entry"), CappedAnalysisNoticeAccuracyRangeRule(min=9.6, max=2552.4), CappedAnalysisNoticeCodeLengthRule(max_length=64)],
    )


class CappedAnalysisNoticeStore(Protocol):
    """Keeps capped analysis notices by code."""

    def find(self, code: str) -> CappedAnalysisNotice | None: ...

    def save(self, item: CappedAnalysisNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisNotice]: ...


@dataclass
class MemoryCappedAnalysisNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisNotice]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisNotice) -> None:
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

    def list(self) -> list[CappedAnalysisNotice]:
        out: list[CappedAnalysisNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_notice_store() -> CappedAnalysisNoticeStore:
    return MemoryCappedAnalysisNoticeStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisNoticeStore
    entries: dict[str, CappedAnalysisNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisNotice]:
        return self.inner.list()


def new_cached_capped_analysis_notice_store(
    inner: MemoryCappedAnalysisNoticeStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisNoticeStore:
    return CachedCappedAnalysisNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisNoticeQuery:
    """Selects capped analysis notices. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisNotice]) -> list[CappedAnalysisNotice]:
        matched: list[CappedAnalysisNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_notices(
    store: CappedAnalysisNoticeStore,
    query: CappedAnalysisNoticeQuery,
) -> list[CappedAnalysisNotice]:
    return query.apply(store.list())


class CappedAnalysisNoticeModifier(Protocol):
    """One step of the capped analysis notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAnalysisNotice, value: float) -> float: ...


@dataclass
class PercentCappedAnalysisNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedAnalysisNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedAnalysisNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedAnalysisNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedAnalysisNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedAnalysisNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedAnalysisNoticeEngine:
    """Runs the capped analysis notice steps in order and keeps a trace of each."""

    steps: list[CappedAnalysisNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedAnalysisNotice) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAnalysisNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_analysis_notice_engine(flags: Registry) -> CappedAnalysisNoticeEngine:
    return CappedAnalysisNoticeEngine(
        steps=[PercentCappedAnalysisNoticeAdjuster(percent=-22.9), FlaggedCappedAnalysisNoticeAdjuster(flags=flags, flag="capped-analysis-notice-primary", percent=7.0), CapCappedAnalysisNoticeAdjuster(cap=13535.0)],
        trace=[],
        floor=2.4,
        ceiling=35600.7,
    )


@dataclass
class CappedAnalysisNoticeReport:
    """Totals of capped analysis notices by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_analysis_notice_report(
    title: str,
    items: list[CappedAnalysisNotice],
    clock: Clock,
) -> CappedAnalysisNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedAnalysisNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedAnalysisNoticeDesk:
    """Moves capped analysis notices through their life cycle and keeps a journal of what it did."""

    store: CappedAnalysisNoticeStore
    validator: CappedAnalysisNoticeValidator
    clock: Clock
    journal: list[str]
    engine: CappedAnalysisNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedAnalysisNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedAnalysisNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped analysis notice {code} not found")
        result = self.engine.run(item)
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


def new_capped_analysis_notice_desk(
    store: CappedAnalysisNoticeStore,
    clock: Clock,
    flags: Registry,
) -> CappedAnalysisNoticeDesk:
    return CappedAnalysisNoticeDesk(
        store=store,
        validator=default_capped_analysis_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_analysis_notice_engine(flags),
    )


def probe_capped_analysis_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-analysis-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_analysis_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
