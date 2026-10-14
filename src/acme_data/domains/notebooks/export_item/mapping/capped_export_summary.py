"""Capped export summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExportSummaryStatus(StrEnum):
    """Where a capped export summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedExportSummary:
    """A capped export summary as the export team keeps it."""

    code: str
    title: str
    duration_minutes: int
    bytes_scanned: int
    threshold: float
    retries: int
    tags: list[str]
    priority: int
    status: CappedExportSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExportSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedExportSummaryStatus) -> bool:
        match self.status:
            case CappedExportSummaryStatus.DRAFT:
                match next_:
                    case CappedExportSummaryStatus.ACTIVE:
                        return True
                return False
            case CappedExportSummaryStatus.PENDING:
                match next_:
                    case CappedExportSummaryStatus.ACTIVE:
                        return True
                return False
            case CappedExportSummaryStatus.ACTIVE:
                return next_ == CappedExportSummaryStatus.CLOSED
            case CappedExportSummaryStatus.SUSPENDED:
                return next_ == CappedExportSummaryStatus.CLOSED
        return False

    def move_to(self, next_: CappedExportSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped export summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped export summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) * float(self.duration_minutes), 2)

    def copy(self) -> CappedExportSummary:
        return CappedExportSummary(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            retries=self.retries,
            tags=self.tags,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_export_summary(code: str, title: str) -> CappedExportSummary:
    """Starts a capped export summary in status draft."""
    return CappedExportSummary(
        code=code,
        title=title,
        duration_minutes=0,
        bytes_scanned=0,
        threshold=0.0,
        retries=0,
        tags=[],
        priority=0,
        status=CappedExportSummaryStatus.DRAFT,
    )


class CappedExportSummaryRule(Protocol):
    """A rule a capped export summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedExportSummary) -> list[str]: ...


@dataclass
class CappedExportSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedExportSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExportSummaryTitleLengthRule:
    max_length: int

    def check(self, item: CappedExportSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExportSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedExportSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CappedExportSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CappedExportSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExportSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: CappedExportSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class CappedExportSummaryValidator:
    """Runs every rule of a capped export summary."""

    rules: list[CappedExportSummaryRule]

    def validate(self, item: CappedExportSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExportSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExportSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_export_summary_validator() -> CappedExportSummaryValidator:
    return CappedExportSummaryValidator(
        rules=[CappedExportSummaryRequiredCodeRule(message="capped export summary needs this field"), CappedExportSummaryTitleLengthRule(max_length=255), CappedExportSummaryAllowedCodeRule(allowed=["manual", "seasonal"]), CappedExportSummaryCodePrefixRule(prefix="REF"), CappedExportSummaryRetriesRangeRule(min=3600, max=3600)],
    )


class CappedExportSummaryStore(Protocol):
    """Keeps capped export summaries by code."""

    def find(self, code: str) -> CappedExportSummary | None: ...

    def save(self, item: CappedExportSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExportSummary]: ...


@dataclass
class MemoryCappedExportSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExportSummary]
    order: list[str]

    def find(self, code: str) -> CappedExportSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExportSummary) -> None:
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

    def list(self) -> list[CappedExportSummary]:
        out: list[CappedExportSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_export_summary_store() -> CappedExportSummaryStore:
    return MemoryCappedExportSummaryStore(items={}, order=[])


@dataclass
class CachedCappedExportSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExportSummaryStore
    entries: dict[str, CappedExportSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExportSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExportSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExportSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExportSummary]:
        return self.inner.list()


def new_cached_capped_export_summary_store(
    inner: MemoryCappedExportSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedExportSummaryStore:
    return CachedCappedExportSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExportSummaryQuery:
    """Selects capped export summaries. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExportSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExportSummary]) -> list[CappedExportSummary]:
        matched: list[CappedExportSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_export_summaries(
    store: CappedExportSummaryStore,
    query: CappedExportSummaryQuery,
) -> list[CappedExportSummary]:
    return query.apply(store.list())


class CappedExportSummaryAdjuster(Protocol):
    """One step of the capped export summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExportSummary, value: float) -> float: ...


@dataclass
class CappedExportSummaryPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CappedExportSummary, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TitleCappedExportSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedExportSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedExportSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExportSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedExportSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedExportSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedExportSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExportSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedExportSummaryEngine:
    """Runs the capped export summary steps in order and keeps a trace of each."""

    steps: list[CappedExportSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedExportSummary) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CappedExportSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_export_summary_engine(flags: Registry) -> CappedExportSummaryEngine:
    return CappedExportSummaryEngine(
        steps=[CappedExportSummaryPriorityOffsetAdjuster(weight=0.53), TitleCappedExportSummaryAdjuster(factors={"retail": 0.72, "west": 0.8, "south": 0.85}), PercentCappedExportSummaryAdjuster(percent=-13.3), FlaggedCappedExportSummaryAdjuster(flags=flags, flag="capped-export-summary-regional", percent=-0.1), TieredCappedExportSummaryAdjuster(bounds=[831.0, 4510.0, 7572.0, 8507.0], rates=[0.86, 0.85, 0.93, 1.07])],
        trace=[],
        floor=4.0,
        ceiling=56428.2,
    )


@dataclass
class CappedExportSummaryReport:
    """Totals of capped export summaries by title."""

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


def build_capped_export_summary_report(
    title: str,
    items: list[CappedExportSummary],
    clock: Clock,
) -> CappedExportSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedExportSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedExportSummaryDesk:
    """Moves capped export summaries through their life cycle and keeps a journal of what it did."""

    store: CappedExportSummaryStore
    validator: CappedExportSummaryValidator
    clock: Clock
    journal: list[str]
    engine: CappedExportSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExportSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExportSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped export summary {code} not found")
        result = self.engine.run(item)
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


def new_capped_export_summary_desk(
    store: CappedExportSummaryStore,
    clock: Clock,
    flags: Registry,
) -> CappedExportSummaryDesk:
    return CappedExportSummaryDesk(
        store=store,
        validator=default_capped_export_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_export_summary_engine(flags),
    )


def capped_export_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84763.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84763.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_export_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_export_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-export-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
