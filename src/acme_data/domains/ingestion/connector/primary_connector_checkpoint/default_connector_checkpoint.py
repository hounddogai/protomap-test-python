"""Default connector checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultConnectorCheckpointStatus(StrEnum):
    """Where a default connector checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultConnectorCheckpoint:
    """One default connector checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    priority: int
    ratio: float
    approved: bool
    duration_minutes: int
    cost: float
    budget: float
    source: str
    window_days: int
    channel: str
    status: DefaultConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConnectorCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultConnectorCheckpointStatus) -> bool:
        match self.status:
            case DefaultConnectorCheckpointStatus.OPEN:
                return next_ == DefaultConnectorCheckpointStatus.RESOLVED or next_ == DefaultConnectorCheckpointStatus.REOPENED
            case DefaultConnectorCheckpointStatus.IN_REVIEW:
                match next_:
                    case DefaultConnectorCheckpointStatus.RESOLVED | DefaultConnectorCheckpointStatus.ARCHIVED:
                        return True
                return False
            case DefaultConnectorCheckpointStatus.RESOLVED:
                return next_ == DefaultConnectorCheckpointStatus.ARCHIVED
            case DefaultConnectorCheckpointStatus.REOPENED:
                return next_ == DefaultConnectorCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.priority) - self.budget, 2)

    def copy(self) -> DefaultConnectorCheckpoint:
        return DefaultConnectorCheckpoint(
            code=self.code,
            name=self.name,
            priority=self.priority,
            ratio=self.ratio,
            approved=self.approved,
            duration_minutes=self.duration_minutes,
            cost=self.cost,
            budget=self.budget,
            source=self.source,
            window_days=self.window_days,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_connector_checkpoint(code: str, name: str) -> DefaultConnectorCheckpoint:
    """Starts a default connector checkpoint in status open."""
    return DefaultConnectorCheckpoint(
        code=code,
        name=name,
        priority=0,
        ratio=0.0,
        approved=False,
        duration_minutes=0,
        cost=0.0,
        budget=0.0,
        source="",
        window_days=0,
        channel="",
        status=DefaultConnectorCheckpointStatus.OPEN,
    )


class DefaultConnectorCheckpointRule(Protocol):
    """A rule a default connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConnectorCheckpoint) -> list[str]: ...


@dataclass
class DefaultConnectorCheckpointApprovedGuardRule:
    limit: int

    def check(self, item: DefaultConnectorCheckpoint) -> list[str]:
        if item.approved and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while approved"]
        return []


@dataclass
class DefaultConnectorCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConnectorCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConnectorCheckpointRequiredChannelRule:
    message: str

    def check(self, item: DefaultConnectorCheckpoint) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConnectorCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConnectorCheckpoint) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConnectorCheckpointValidator:
    """Runs every rule of a default connector checkpoint."""

    rules: list[DefaultConnectorCheckpointRule]

    def validate(self, item: DefaultConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_connector_checkpoint_validator() -> DefaultConnectorCheckpointValidator:
    return DefaultConnectorCheckpointValidator(
        rules=[DefaultConnectorCheckpointApprovedGuardRule(limit=32), DefaultConnectorCheckpointCodeLengthRule(max_length=3600), DefaultConnectorCheckpointRequiredChannelRule(message="default connector checkpoint needs a value"), DefaultConnectorCheckpointDurationMinutesRangeRule(min=64, max=86400)],
    )


class DefaultConnectorCheckpointStore(Protocol):
    """Keeps default connector checkpoints by code."""

    def find(self, code: str) -> DefaultConnectorCheckpoint | None: ...

    def save(self, item: DefaultConnectorCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConnectorCheckpoint]: ...


@dataclass
class MemoryDefaultConnectorCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConnectorCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultConnectorCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConnectorCheckpoint) -> None:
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

    def list(self) -> list[DefaultConnectorCheckpoint]:
        out: list[DefaultConnectorCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_connector_checkpoint_store() -> DefaultConnectorCheckpointStore:
    return MemoryDefaultConnectorCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultConnectorCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConnectorCheckpointStore
    entries: dict[str, DefaultConnectorCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConnectorCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConnectorCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConnectorCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConnectorCheckpoint]:
        return self.inner.list()


def new_cached_default_connector_checkpoint_store(
    inner: MemoryDefaultConnectorCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultConnectorCheckpointStore:
    return CachedDefaultConnectorCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConnectorCheckpointQuery:
    """Selects default connector checkpoints. Empty fields match all."""

    source: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConnectorCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConnectorCheckpoint]) -> list[DefaultConnectorCheckpoint]:
        matched: list[DefaultConnectorCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_connector_checkpoints(
    store: DefaultConnectorCheckpointStore,
    query: DefaultConnectorCheckpointQuery,
) -> list[DefaultConnectorCheckpoint]:
    return query.apply(store.list())


class DefaultConnectorCheckpointAdjuster(Protocol):
    """One step of the default connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedDefaultConnectorCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultConnectorCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultConnectorCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultConnectorCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceDefaultConnectorCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultConnectorCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConnectorCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultConnectorCheckpointEngine:
    """Runs the default connector checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultConnectorCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultConnectorCheckpoint) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_connector_checkpoint_engine(flags: Registry) -> DefaultConnectorCheckpointEngine:
    return DefaultConnectorCheckpointEngine(
        steps=[FlaggedDefaultConnectorCheckpointAdjuster(flags=flags, flag="default-connector-checkpoint-primary", percent=-8.2), CapDefaultConnectorCheckpointAdjuster(cap=36361.0), MinimumDefaultConnectorCheckpointAdjuster(minimum=20.0), PercentDefaultConnectorCheckpointAdjuster(percent=-22.2), SourceDefaultConnectorCheckpointAdjuster(factors={"east": 1.03}), RoundingDefaultConnectorCheckpointAdjuster(step=5.0)],
        trace=[],
        floor=4.1,
        ceiling=70455.2,
    )


@dataclass
class DefaultConnectorCheckpointView:
    """How screens and exports show a default connector checkpoint."""

    code_text: str
    name: str
    priority_text: str
    ratio: str
    approved_text: str
    duration_minutes: str
    cost_text: str
    budget: str
    source: str
    window_days: str
    channel: str
    status_label: str


def to_default_connector_checkpoint_view(item: DefaultConnectorCheckpoint) -> DefaultConnectorCheckpointView:
    return DefaultConnectorCheckpointView(
        code_text=item.code,
        name=truncate(item.name, 40),
        priority_text=str(item.priority),
        ratio=format(item.ratio, ".2f"),
        approved_text=f"{item.approved}",
        duration_minutes=str(item.duration_minutes),
        cost_text=format(item.cost, ".2f"),
        budget=format(item.budget, ".2f"),
        source=item.source,
        window_days=str(item.window_days),
        channel=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_default_connector_checkpoint_views(
    items: list[DefaultConnectorCheckpoint],
) -> list[DefaultConnectorCheckpointView]:
    views: list[DefaultConnectorCheckpointView] = []
    for item in items:
        views.append(to_default_connector_checkpoint_view(item))
    return views


def sum_default_connector_checkpoint_view(view: DefaultConnectorCheckpointView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_ratio = float(view.ratio)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_priority) + parsed_ratio + float(parsed_duration_minutes)


@dataclass
class DefaultConnectorCheckpointReport:
    """Totals of default connector checkpoints by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_connector_checkpoint_report(
    title: str,
    items: list[DefaultConnectorCheckpoint],
    clock: Clock,
) -> DefaultConnectorCheckpointReport:
    groups: dict[str, list[DefaultConnectorCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultConnectorCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DefaultConnectorCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultConnectorCheckpointDesk:
    """Moves default connector checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultConnectorCheckpointStore
    validator: DefaultConnectorCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConnectorCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default connector checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConnectorCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default connector checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConnectorCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default connector checkpoint {code} not found")
        result = self.engine.compute(item)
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


def new_default_connector_checkpoint_desk(
    store: DefaultConnectorCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> DefaultConnectorCheckpointDesk:
    return DefaultConnectorCheckpointDesk(
        store=store,
        validator=default_default_connector_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_default_connector_checkpoint_engine(flags),
    )


def default_connector_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_connector_checkpoint_code(code: str) -> str:
    """Puts a default connector checkpoint code in its canonical DCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCC-"):
        return clean
    return f"DCC-{clean.replace(' ', '-')}"


def default_connector_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
