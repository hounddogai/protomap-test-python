"""Batched check run targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedCheckRunTargetStatus(StrEnum):
    """Where a batched check run target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedCheckRunTarget:
    """A batched check run target as the check run team keeps it."""

    code: str
    title: str
    column: str
    freshness_hours: int
    active: bool
    status: BatchedCheckRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCheckRunTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedCheckRunTargetStatus) -> bool:
        match self.status:
            case BatchedCheckRunTargetStatus.NEW:
                match next_:
                    case BatchedCheckRunTargetStatus.FAILED:
                        return True
                return False
            case BatchedCheckRunTargetStatus.QUEUED:
                match next_:
                    case BatchedCheckRunTargetStatus.RUNNING | BatchedCheckRunTargetStatus.FAILED:
                        return True
                return False
            case BatchedCheckRunTargetStatus.RUNNING:
                match next_:
                    case BatchedCheckRunTargetStatus.DONE | BatchedCheckRunTargetStatus.FAILED:
                        return True
                return False
            case BatchedCheckRunTargetStatus.DONE:
                match next_:
                    case BatchedCheckRunTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCheckRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched check run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched check run target'} {self.code}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> BatchedCheckRunTarget:
        return BatchedCheckRunTarget(
            code=self.code,
            title=self.title,
            column=self.column,
            freshness_hours=self.freshness_hours,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_check_run_target(code: str, title: str) -> BatchedCheckRunTarget:
    """Starts a batched check run target in status new."""
    return BatchedCheckRunTarget(
        code=code,
        title=title,
        column="",
        freshness_hours=0,
        active=False,
        status=BatchedCheckRunTargetStatus.NEW,
    )


class BatchedCheckRunTargetRule(Protocol):
    """A rule a batched check run target must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCheckRunTarget) -> list[str]: ...


@dataclass
class BatchedCheckRunTargetRequiredCodeRule:
    message: str

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunTargetTitleLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCheckRunTargetFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedCheckRunTargetCodeLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunTargetColumnLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunTarget) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunTargetValidator:
    """Runs every rule of a batched check run target."""

    rules: list[BatchedCheckRunTargetRule]

    def validate(self, item: BatchedCheckRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCheckRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCheckRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_check_run_target_validator() -> BatchedCheckRunTargetValidator:
    return BatchedCheckRunTargetValidator(
        rules=[BatchedCheckRunTargetRequiredCodeRule(message="batched check run target needs this field"), BatchedCheckRunTargetTitleLengthRule(max_length=32), BatchedCheckRunTargetCodePrefixRule(prefix="Q"), BatchedCheckRunTargetFreshnessHoursRangeRule(min=3600, max=86400), BatchedCheckRunTargetCodeLengthRule(max_length=80), BatchedCheckRunTargetColumnLengthRule(max_length=255)],
    )


class BatchedCheckRunTargetStore(Protocol):
    """Keeps batched check run targets by code."""

    def find(self, code: str) -> BatchedCheckRunTarget | None: ...

    def save(self, item: BatchedCheckRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCheckRunTarget]: ...


@dataclass
class MemoryBatchedCheckRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCheckRunTarget]
    order: list[str]

    def find(self, code: str) -> BatchedCheckRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCheckRunTarget) -> None:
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

    def list(self) -> list[BatchedCheckRunTarget]:
        out: list[BatchedCheckRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_check_run_target_store() -> BatchedCheckRunTargetStore:
    return MemoryBatchedCheckRunTargetStore(items={}, order=[])


@dataclass
class CachedBatchedCheckRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCheckRunTargetStore
    entries: dict[str, BatchedCheckRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCheckRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCheckRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCheckRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCheckRunTarget]:
        return self.inner.list()


def new_cached_batched_check_run_target_store(
    inner: MemoryBatchedCheckRunTargetStore,
    ttl: int,
    clock: Clock,
) -> BatchedCheckRunTargetStore:
    return CachedBatchedCheckRunTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCheckRunTargetQuery:
    """Selects batched check run targets. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCheckRunTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCheckRunTarget]) -> list[BatchedCheckRunTarget]:
        matched: list[BatchedCheckRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_check_run_targets(
    store: BatchedCheckRunTargetStore,
    query: BatchedCheckRunTargetQuery,
) -> list[BatchedCheckRunTarget]:
    return query.apply(store.list())


class BatchedCheckRunTargetAdjuster(Protocol):
    """One step of the batched check run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCheckRunTarget, value: float) -> float: ...


@dataclass
class CapBatchedCheckRunTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCheckRunTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedCheckRunTargetFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: BatchedCheckRunTarget, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentBatchedCheckRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCheckRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedCheckRunTargetEngine:
    """Runs the batched check run target steps in order and keeps a trace of each."""

    steps: list[BatchedCheckRunTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedCheckRunTarget) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[BatchedCheckRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_check_run_target_engine() -> BatchedCheckRunTargetEngine:
    return BatchedCheckRunTargetEngine(
        steps=[CapBatchedCheckRunTargetAdjuster(cap=4326.0), BatchedCheckRunTargetFreshnessHoursOffsetAdjuster(weight=0.47), PercentBatchedCheckRunTargetAdjuster(percent=19.3)],
        trace=[],
        floor=2.9,
        ceiling=18490.7,
    )


@dataclass
class BatchedCheckRunTargetView:
    """How screens and exports show a batched check run target."""

    code_text: str
    title_text: str
    column: str
    freshness_hours: str
    active: str
    status_label: str


def to_batched_check_run_target_view(item: BatchedCheckRunTarget) -> BatchedCheckRunTargetView:
    return BatchedCheckRunTargetView(
        code_text=item.code,
        title_text=item.title,
        column=item.column,
        freshness_hours=str(item.freshness_hours),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_check_run_target_views(items: list[BatchedCheckRunTarget]) -> list[BatchedCheckRunTargetView]:
    views: list[BatchedCheckRunTargetView] = []
    for item in items:
        views.append(to_batched_check_run_target_view(item))
    return views


def sum_batched_check_run_target_view(view: BatchedCheckRunTargetView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


@dataclass
class BatchedCheckRunTargetReport:
    """Totals of batched check run targets by title."""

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


def build_batched_check_run_target_report(
    title: str,
    items: list[BatchedCheckRunTarget],
    clock: Clock,
) -> BatchedCheckRunTargetReport:
    groups: dict[str, list[BatchedCheckRunTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCheckRunTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedCheckRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCheckRunTargetService:
    """Moves batched check run targets through their life cycle and keeps a journal of what it did."""

    store: BatchedCheckRunTargetStore
    validator: BatchedCheckRunTargetValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCheckRunTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run target {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCheckRunTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCheckRunTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run target {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_check_run_target_service(
    store: BatchedCheckRunTargetStore,
    clock: Clock,
) -> BatchedCheckRunTargetService:
    return BatchedCheckRunTargetService(
        store=store,
        validator=default_batched_check_run_target_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_check_run_target_engine(),
    )


def normalize_batched_check_run_target_code(code: str) -> str:
    """Puts a batched check run target code in its canonical BCRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCRT-"):
        return clean
    return f"BCRT-{clean.replace(' ', '-')}"


def probe_batched_check_run_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-check-run-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_check_run_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_check_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
