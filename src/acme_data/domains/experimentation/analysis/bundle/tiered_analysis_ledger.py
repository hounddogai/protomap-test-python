"""Tiered analysis ledgers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredAnalysisLedgerStatus(StrEnum):
    """Where a tiered analysis ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredAnalysisLedger:
    """A tiered analysis ledger as the analysis team keeps it."""

    code: str
    name: str
    channel: str
    tags: list[str]
    column: str
    notes: str
    ratio: float
    region: str
    status: TieredAnalysisLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisLedgerStatus) -> bool:
        match self.status:
            case TieredAnalysisLedgerStatus.PLANNED:
                return next_ == TieredAnalysisLedgerStatus.SCHEDULED or next_ == TieredAnalysisLedgerStatus.COMPLETED
            case TieredAnalysisLedgerStatus.SCHEDULED:
                match next_:
                    case TieredAnalysisLedgerStatus.CANCELLED:
                        return True
                return False
            case TieredAnalysisLedgerStatus.IN_PROGRESS:
                return next_ == TieredAnalysisLedgerStatus.COMPLETED or next_ == TieredAnalysisLedgerStatus.CANCELLED
            case TieredAnalysisLedgerStatus.COMPLETED:
                match next_:
                    case TieredAnalysisLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredAnalysisLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered analysis ledger'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> TieredAnalysisLedger:
        return TieredAnalysisLedger(
            code=self.code,
            name=self.name,
            channel=self.channel,
            tags=self.tags,
            column=self.column,
            notes=self.notes,
            ratio=self.ratio,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_analysis_ledger(code: str, name: str) -> TieredAnalysisLedger:
    """Starts a tiered analysis ledger in status planned."""
    return TieredAnalysisLedger(
        code=code,
        name=name,
        channel="",
        tags=[],
        column="",
        notes="",
        ratio=0.0,
        region="",
        status=TieredAnalysisLedgerStatus.PLANNED,
    )


class TieredAnalysisLedgerRule(Protocol):
    """A rule a tiered analysis ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredAnalysisLedger) -> list[str]: ...


@dataclass
class TieredAnalysisLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredAnalysisLedgerColumnLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisLedgerRequiredCodeRule:
    message: str

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAnalysisLedgerTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TieredAnalysisLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class TieredAnalysisLedgerNameLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisLedgerValidator:
    """Runs every rule of a tiered analysis ledger."""

    rules: list[TieredAnalysisLedgerRule]

    def validate(self, item: TieredAnalysisLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAnalysisLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAnalysisLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_analysis_ledger_validator() -> TieredAnalysisLedgerValidator:
    return TieredAnalysisLedgerValidator(
        rules=[TieredAnalysisLedgerRatioRangeRule(min=4.6, max=3343.9), TieredAnalysisLedgerColumnLengthRule(max_length=255), TieredAnalysisLedgerRequiredCodeRule(message="tiered analysis ledger needs an entry"), TieredAnalysisLedgerTagsLimitRule(max_count=120, banned=["strict", "weighted", "primary"]), TieredAnalysisLedgerAllowedCodeRule(allowed=["batched", "regional"]), TieredAnalysisLedgerNameLengthRule(max_length=16)],
    )


class TieredAnalysisLedgerStore(Protocol):
    """Keeps tiered analysis ledgers by code."""

    def find(self, code: str) -> TieredAnalysisLedger | None: ...

    def save(self, item: TieredAnalysisLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredAnalysisLedger]: ...


@dataclass
class MemoryTieredAnalysisLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredAnalysisLedger]
    order: list[str]

    def find(self, code: str) -> TieredAnalysisLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredAnalysisLedger) -> None:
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

    def list(self) -> list[TieredAnalysisLedger]:
        out: list[TieredAnalysisLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_analysis_ledger_store() -> TieredAnalysisLedgerStore:
    return MemoryTieredAnalysisLedgerStore(items={}, order=[])


@dataclass
class CachedTieredAnalysisLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredAnalysisLedgerStore
    entries: dict[str, TieredAnalysisLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredAnalysisLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredAnalysisLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredAnalysisLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredAnalysisLedger]:
        return self.inner.list()


def new_cached_tiered_analysis_ledger_store(
    inner: MemoryTieredAnalysisLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredAnalysisLedgerStore:
    return CachedTieredAnalysisLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredAnalysisLedgerQuery:
    """Selects tiered analysis ledgers. Empty fields match all."""

    channel: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredAnalysisLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredAnalysisLedger]) -> list[TieredAnalysisLedger]:
        matched: list[TieredAnalysisLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_analysis_ledgers(
    store: TieredAnalysisLedgerStore,
    query: TieredAnalysisLedgerQuery,
) -> list[TieredAnalysisLedger]:
    return query.apply(store.list())


@dataclass
class TieredAnalysisLedgerView:
    """How screens and exports show a tiered analysis ledger."""

    code_text: str
    name: str
    channel_text: str
    column: str
    notes: str
    ratio: str
    region: str
    status_label: str


def to_tiered_analysis_ledger_view(item: TieredAnalysisLedger) -> TieredAnalysisLedgerView:
    return TieredAnalysisLedgerView(
        code_text=item.code,
        name=truncate(item.name, 120),
        channel_text=item.channel,
        column=item.column,
        notes=item.notes,
        ratio=format(item.ratio, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_analysis_ledger_views(items: list[TieredAnalysisLedger]) -> list[TieredAnalysisLedgerView]:
    views: list[TieredAnalysisLedgerView] = []
    for item in items:
        views.append(to_tiered_analysis_ledger_view(item))
    return views


def sum_tiered_analysis_ledger_view(view: TieredAnalysisLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class TieredAnalysisLedgerReport:
    """Totals of tiered analysis ledgers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tiered_analysis_ledger_report(
    title: str,
    items: list[TieredAnalysisLedger],
    clock: Clock,
) -> TieredAnalysisLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredAnalysisLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredAnalysisLedgerCoordinator:
    """Moves tiered analysis ledgers through their life cycle and keeps a journal of what it did."""

    store: TieredAnalysisLedgerStore
    validator: TieredAnalysisLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered analysis ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredAnalysisLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered analysis ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredAnalysisLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_tiered_analysis_ledger_coordinator(
    store: TieredAnalysisLedgerStore,
    clock: Clock,
) -> TieredAnalysisLedgerCoordinator:
    return TieredAnalysisLedgerCoordinator(
        store=store,
        validator=default_tiered_analysis_ledger_validator(),
        clock=clock,
        journal=[],
    )


def probe_tiered_analysis_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-analysis-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_analysis_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
