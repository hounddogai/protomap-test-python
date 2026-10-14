"""Backfill baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillBaselineStatus(StrEnum):
    """Where a backfill baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BackfillBaseline:
    """The record of a backfill baseline and its current status."""

    code: str
    label: str
    pinned: bool
    title: str
    channel: str
    row_count: int
    ceiling: float
    owner_team: str
    batch_size: int
    tags: list[str]
    status: BackfillBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BackfillBaselineStatus) -> bool:
        match self.status:
            case BackfillBaselineStatus.NEW:
                return next_ == BackfillBaselineStatus.QUEUED
            case BackfillBaselineStatus.QUEUED:
                return next_ == BackfillBaselineStatus.RUNNING or next_ == BackfillBaselineStatus.DONE
            case BackfillBaselineStatus.RUNNING:
                match next_:
                    case BackfillBaselineStatus.DONE | BackfillBaselineStatus.FAILED:
                        return True
                return False
            case BackfillBaselineStatus.DONE:
                return next_ == BackfillBaselineStatus.FAILED
        return False

    def move_to(self, next_: BackfillBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.row_count) * float(self.batch_size), 2)

    def copy(self) -> BackfillBaseline:
        return BackfillBaseline(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            title=self.title,
            channel=self.channel,
            row_count=self.row_count,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_backfill_baseline(code: str, label: str) -> BackfillBaseline:
    """Starts a backfill baseline in status new."""
    return BackfillBaseline(
        code=code,
        label=label,
        pinned=False,
        title="",
        channel="",
        row_count=0,
        ceiling=0.0,
        owner_team="",
        batch_size=0,
        tags=[],
        status=BackfillBaselineStatus.NEW,
    )


class BackfillBaselineRule(Protocol):
    """A rule a backfill baseline must pass. Check returns its problems, or none."""

    def check(self, item: BackfillBaseline) -> list[str]: ...


@dataclass
class BackfillBaselineChannelLengthRule:
    max_length: int

    def check(self, item: BackfillBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillBaselineBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BackfillBaseline) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillBaselineRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BackfillBaseline) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillBaselineRequiredTitleRule:
    message: str

    def check(self, item: BackfillBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillBaselineValidator:
    """Runs every rule of a backfill baseline."""

    rules: list[BackfillBaselineRule]

    def validate(self, item: BackfillBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_baseline_validator() -> BackfillBaselineValidator:
    return BackfillBaselineValidator(
        rules=[BackfillBaselineChannelLengthRule(max_length=64), BackfillBaselineBatchSizeRangeRule(min=64, max=120), BackfillBaselineRowCountRangeRule(min=64, max=120), BackfillBaselineRequiredTitleRule(message="backfill baseline needs a value")],
    )


class BackfillBaselineStore(Protocol):
    """Keeps backfill baselines by code."""

    def find(self, code: str) -> BackfillBaseline | None: ...

    def save(self, item: BackfillBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillBaseline]: ...


@dataclass
class MemoryBackfillBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillBaseline]
    order: list[str]

    def find(self, code: str) -> BackfillBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillBaseline) -> None:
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

    def list(self) -> list[BackfillBaseline]:
        out: list[BackfillBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_baseline_store() -> BackfillBaselineStore:
    return MemoryBackfillBaselineStore(items={}, order=[])


@dataclass
class CachedBackfillBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillBaselineStore
    entries: dict[str, BackfillBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillBaseline]:
        return self.inner.list()


def new_cached_backfill_baseline_store(
    inner: MemoryBackfillBaselineStore,
    ttl: int,
    clock: Clock,
) -> BackfillBaselineStore:
    return CachedBackfillBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillBaselineQuery:
    """Selects backfill baselines. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillBaseline]) -> list[BackfillBaseline]:
        matched: list[BackfillBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_baselines(store: BackfillBaselineStore, query: BackfillBaselineQuery) -> list[BackfillBaseline]:
    return query.apply(store.list())


class BackfillBaselineFactor(Protocol):
    """One step of the backfill baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillBaseline, value: float) -> float: ...


@dataclass
class RoundingBackfillBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBackfillBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBackfillBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBackfillBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillBaselineEngine:
    """Runs the backfill baseline steps in order and keeps a trace of each."""

    steps: list[BackfillBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillBaseline) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_baseline_engine(flags: Registry) -> BackfillBaselineEngine:
    return BackfillBaselineEngine(
        steps=[RoundingBackfillBaselineAdjuster(step=0.05), TieredBackfillBaselineAdjuster(bounds=[858.0, 7870.0, 9483.0], rates=[0.92, 1.07, 0.87]), MinimumBackfillBaselineAdjuster(minimum=33.3), FlaggedBackfillBaselineAdjuster(flags=flags, flag="backfill-baseline-adaptive", percent=0.6)],
        trace=[],
        floor=0.5,
        ceiling=77162.4,
    )


@dataclass
class BackfillBaselineView:
    """How screens and exports show a backfill baseline."""

    code: str
    label: str
    pinned: str
    title: str
    channel_text: str
    row_count: str
    ceiling: str
    owner_team_text: str
    batch_size: str
    status_label: str


def to_backfill_baseline_view(item: BackfillBaseline) -> BackfillBaselineView:
    return BackfillBaselineView(
        code=truncate(item.code, 64),
        label=item.label,
        pinned=f"{item.pinned}",
        title=item.title,
        channel_text=item.channel,
        row_count=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        owner_team_text=truncate(item.owner_team, 120),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_baseline_views(items: list[BackfillBaseline]) -> list[BackfillBaselineView]:
    views: list[BackfillBaselineView] = []
    for item in items:
        views.append(to_backfill_baseline_view(item))
    return views


def sum_backfill_baseline_view(view: BackfillBaselineView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_ceiling = float(view.ceiling)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_row_count) + parsed_ceiling + float(parsed_batch_size)


@dataclass
class BackfillBaselineReport:
    """Totals of backfill baselines by channel."""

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


def build_backfill_baseline_report(
    title: str,
    items: list[BackfillBaseline],
    clock: Clock,
) -> BackfillBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return BackfillBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillBaselineManager:
    """Moves backfill baselines through their life cycle and keeps a journal of what it did."""

    store: BackfillBaselineStore
    validator: BackfillBaselineValidator
    clock: Clock
    journal: list[str]
    engine: BackfillBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill baseline {code} not found")
        result = self.engine.evaluate(item)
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


def new_backfill_baseline_manager(
    store: BackfillBaselineStore,
    clock: Clock,
    flags: Registry,
) -> BackfillBaselineManager:
    return BackfillBaselineManager(
        store=store,
        validator=default_backfill_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_baseline_engine(flags),
    )


def backfill_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_backfill_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_backfill_baseline_code(code: str) -> str:
    """Puts a backfill baseline code in its canonical BB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BB-"):
        return clean
    return f"BB-{clean.replace(' ', '-')}"
