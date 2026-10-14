"""Regional dead letter checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDeadLetterCheckpointStatus(StrEnum):
    """Where a regional dead letter checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalDeadLetterCheckpoint:
    """The record of a regional dead letter checkpoint and its current status."""

    code: str
    title: str
    pinned: bool
    region: str
    approved: bool
    margin: float
    dataset_id: str
    status: RegionalDeadLetterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDeadLetterCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalDeadLetterCheckpointStatus) -> bool:
        match self.status:
            case RegionalDeadLetterCheckpointStatus.IDLE:
                return next_ == RegionalDeadLetterCheckpointStatus.STOPPED
            case RegionalDeadLetterCheckpointStatus.WARMING:
                return next_ == RegionalDeadLetterCheckpointStatus.READY or next_ == RegionalDeadLetterCheckpointStatus.DRAINING
            case RegionalDeadLetterCheckpointStatus.READY:
                match next_:
                    case RegionalDeadLetterCheckpointStatus.DRAINING | RegionalDeadLetterCheckpointStatus.STOPPED:
                        return True
                return False
            case RegionalDeadLetterCheckpointStatus.DRAINING:
                return next_ == RegionalDeadLetterCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: RegionalDeadLetterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dead letter checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> RegionalDeadLetterCheckpoint:
        return RegionalDeadLetterCheckpoint(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            region=self.region,
            approved=self.approved,
            margin=self.margin,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_dead_letter_checkpoint(code: str, title: str) -> RegionalDeadLetterCheckpoint:
    """Starts a regional dead letter checkpoint in status idle."""
    return RegionalDeadLetterCheckpoint(
        code=code,
        title=title,
        pinned=False,
        region="",
        approved=False,
        margin=0.0,
        dataset_id="",
        status=RegionalDeadLetterCheckpointStatus.IDLE,
    )


class RegionalDeadLetterCheckpointRule(Protocol):
    """A rule a regional dead letter checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDeadLetterCheckpoint) -> list[str]: ...


@dataclass
class RegionalDeadLetterCheckpointDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalDeadLetterCheckpoint) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDeadLetterCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: RegionalDeadLetterCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDeadLetterCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDeadLetterCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDeadLetterCheckpointValidator:
    """Runs every rule of a regional dead letter checkpoint."""

    rules: list[RegionalDeadLetterCheckpointRule]

    def validate(self, item: RegionalDeadLetterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDeadLetterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDeadLetterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_dead_letter_checkpoint_validator() -> RegionalDeadLetterCheckpointValidator:
    return RegionalDeadLetterCheckpointValidator(
        rules=[RegionalDeadLetterCheckpointDatasetIdLengthRule(max_length=120), RegionalDeadLetterCheckpointTitleLengthRule(max_length=86400), RegionalDeadLetterCheckpointCodePrefixRule(prefix="OPS")],
    )


class RegionalDeadLetterCheckpointStore(Protocol):
    """Keeps regional dead letter checkpoints by code."""

    def find(self, code: str) -> RegionalDeadLetterCheckpoint | None: ...

    def save(self, item: RegionalDeadLetterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDeadLetterCheckpoint]: ...


@dataclass
class MemoryRegionalDeadLetterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDeadLetterCheckpoint]
    order: list[str]

    def find(self, code: str) -> RegionalDeadLetterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDeadLetterCheckpoint) -> None:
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

    def list(self) -> list[RegionalDeadLetterCheckpoint]:
        out: list[RegionalDeadLetterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dead_letter_checkpoint_store() -> RegionalDeadLetterCheckpointStore:
    return MemoryRegionalDeadLetterCheckpointStore(items={}, order=[])


@dataclass
class CachedRegionalDeadLetterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDeadLetterCheckpointStore
    entries: dict[str, RegionalDeadLetterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDeadLetterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDeadLetterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDeadLetterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDeadLetterCheckpoint]:
        return self.inner.list()


def new_cached_regional_dead_letter_checkpoint_store(
    inner: MemoryRegionalDeadLetterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RegionalDeadLetterCheckpointStore:
    return CachedRegionalDeadLetterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDeadLetterCheckpointQuery:
    """Selects regional dead letter checkpoints. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDeadLetterCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDeadLetterCheckpoint]) -> list[RegionalDeadLetterCheckpoint]:
        matched: list[RegionalDeadLetterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dead_letter_checkpoints(
    store: RegionalDeadLetterCheckpointStore,
    query: RegionalDeadLetterCheckpointQuery,
) -> list[RegionalDeadLetterCheckpoint]:
    return query.apply(store.list())


class RegionalDeadLetterCheckpointAdjuster(Protocol):
    """One step of the regional dead letter checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDeadLetterCheckpoint, value: float) -> float: ...


@dataclass
class CapRegionalDeadLetterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalDeadLetterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalDeadLetterCheckpointMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RegionalDeadLetterCheckpoint, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredRegionalDeadLetterCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDeadLetterCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalDeadLetterCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalDeadLetterCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalDeadLetterCheckpointEngine:
    """Runs the regional dead letter checkpoint steps in order and keeps a trace of each."""

    steps: list[RegionalDeadLetterCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalDeadLetterCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalDeadLetterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_dead_letter_checkpoint_engine() -> RegionalDeadLetterCheckpointEngine:
    return RegionalDeadLetterCheckpointEngine(
        steps=[CapRegionalDeadLetterCheckpointAdjuster(cap=10551.0), RegionalDeadLetterCheckpointMarginOffsetAdjuster(weight=1.43), TieredRegionalDeadLetterCheckpointAdjuster(bounds=[728.0, 1796.0, 4509.0, 4740.0], rates=[0.97, 0.87, 0.97, 0.97]), RoundingRegionalDeadLetterCheckpointAdjuster(step=0.5)],
        trace=[],
        floor=0.7,
        ceiling=35353.4,
    )


@dataclass
class RegionalDeadLetterCheckpointView:
    """How screens and exports show a regional dead letter checkpoint."""

    code: str
    title_text: str
    pinned: str
    region_text: str
    approved: str
    margin: str
    dataset_id_text: str
    status_label: str


def to_regional_dead_letter_checkpoint_view(item: RegionalDeadLetterCheckpoint) -> RegionalDeadLetterCheckpointView:
    return RegionalDeadLetterCheckpointView(
        code=item.code,
        title_text=item.title,
        pinned=f"{item.pinned}",
        region_text=truncate(item.region, 120),
        approved=f"{item.approved}",
        margin=format(item.margin, ".2f"),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_dead_letter_checkpoint_views(
    items: list[RegionalDeadLetterCheckpoint],
) -> list[RegionalDeadLetterCheckpointView]:
    views: list[RegionalDeadLetterCheckpointView] = []
    for item in items:
        views.append(to_regional_dead_letter_checkpoint_view(item))
    return views


def sum_regional_dead_letter_checkpoint_view(view: RegionalDeadLetterCheckpointView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class RegionalDeadLetterCheckpointReport:
    """Totals of regional dead letter checkpoints by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_regional_dead_letter_checkpoint_report(
    title: str,
    items: list[RegionalDeadLetterCheckpoint],
    clock: Clock,
) -> RegionalDeadLetterCheckpointReport:
    groups: dict[str, list[RegionalDeadLetterCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalDeadLetterCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalDeadLetterCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalDeadLetterCheckpointWorkflow:
    """Moves regional dead letter checkpoints through their life cycle and keeps a journal of what it did."""

    store: RegionalDeadLetterCheckpointStore
    validator: RegionalDeadLetterCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: RegionalDeadLetterCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dead letter checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDeadLetterCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dead letter checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDeadLetterCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dead letter checkpoint {code} not found")
        result = self.engine.price(item)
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


def new_regional_dead_letter_checkpoint_workflow(
    store: RegionalDeadLetterCheckpointStore,
    clock: Clock,
) -> RegionalDeadLetterCheckpointWorkflow:
    return RegionalDeadLetterCheckpointWorkflow(
        store=store,
        validator=default_regional_dead_letter_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_dead_letter_checkpoint_engine(),
    )


def regional_dead_letter_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def regional_dead_letter_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28820.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28820.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_dead_letter_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_regional_dead_letter_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
