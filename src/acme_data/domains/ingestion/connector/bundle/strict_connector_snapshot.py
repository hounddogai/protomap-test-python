"""Strict connector snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConnectorSnapshotStatus(StrEnum):
    """Where a strict connector snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictConnectorSnapshot:
    """A strict connector snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    grace_days: int
    archived: bool
    channel: str
    source: str
    status: StrictConnectorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConnectorSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictConnectorSnapshotStatus) -> bool:
        match self.status:
            case StrictConnectorSnapshotStatus.NEW:
                match next_:
                    case StrictConnectorSnapshotStatus.FAILED:
                        return True
                return False
            case StrictConnectorSnapshotStatus.QUEUED:
                return next_ == StrictConnectorSnapshotStatus.RUNNING or next_ == StrictConnectorSnapshotStatus.FAILED
            case StrictConnectorSnapshotStatus.RUNNING:
                return next_ == StrictConnectorSnapshotStatus.DONE or next_ == StrictConnectorSnapshotStatus.FAILED
            case StrictConnectorSnapshotStatus.DONE:
                match next_:
                    case StrictConnectorSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConnectorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict connector snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> StrictConnectorSnapshot:
        return StrictConnectorSnapshot(
            code=self.code,
            title=self.title,
            tags=self.tags,
            grace_days=self.grace_days,
            archived=self.archived,
            channel=self.channel,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_connector_snapshot(code: str, title: str) -> StrictConnectorSnapshot:
    """Starts a strict connector snapshot in status new."""
    return StrictConnectorSnapshot(
        code=code,
        title=title,
        tags=[],
        grace_days=0,
        archived=False,
        channel="",
        source="",
        status=StrictConnectorSnapshotStatus.NEW,
    )


class StrictConnectorSnapshotRule(Protocol):
    """A rule a strict connector snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StrictConnectorSnapshot) -> list[str]: ...


@dataclass
class StrictConnectorSnapshotRequiredSourceRule:
    message: str

    def check(self, item: StrictConnectorSnapshot) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConnectorSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: StrictConnectorSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConnectorSnapshotTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictConnectorSnapshot) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictConnectorSnapshotChannelLengthRule:
    max_length: int

    def check(self, item: StrictConnectorSnapshot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConnectorSnapshotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictConnectorSnapshot) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConnectorSnapshotValidator:
    """Runs every rule of a strict connector snapshot."""

    rules: list[StrictConnectorSnapshotRule]

    def validate(self, item: StrictConnectorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConnectorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConnectorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_connector_snapshot_validator() -> StrictConnectorSnapshotValidator:
    return StrictConnectorSnapshotValidator(
        rules=[StrictConnectorSnapshotRequiredSourceRule(message="strict connector snapshot needs a value"), StrictConnectorSnapshotCodeLengthRule(max_length=16), StrictConnectorSnapshotTagsLimitRule(max_count=86400, banned=["lenient"]), StrictConnectorSnapshotChannelLengthRule(max_length=80), StrictConnectorSnapshotGraceDaysRangeRule(min=32, max=86400)],
    )


class StrictConnectorSnapshotStore(Protocol):
    """Keeps strict connector snapshots by code."""

    def find(self, code: str) -> StrictConnectorSnapshot | None: ...

    def save(self, item: StrictConnectorSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConnectorSnapshot]: ...


@dataclass
class MemoryStrictConnectorSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConnectorSnapshot]
    order: list[str]

    def find(self, code: str) -> StrictConnectorSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConnectorSnapshot) -> None:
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

    def list(self) -> list[StrictConnectorSnapshot]:
        out: list[StrictConnectorSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_connector_snapshot_store() -> StrictConnectorSnapshotStore:
    return MemoryStrictConnectorSnapshotStore(items={}, order=[])


@dataclass
class CachedStrictConnectorSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConnectorSnapshotStore
    entries: dict[str, StrictConnectorSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConnectorSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConnectorSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConnectorSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConnectorSnapshot]:
        return self.inner.list()


def new_cached_strict_connector_snapshot_store(
    inner: MemoryStrictConnectorSnapshotStore,
    ttl: int,
    clock: Clock,
) -> StrictConnectorSnapshotStore:
    return CachedStrictConnectorSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConnectorSnapshotQuery:
    """Selects strict connector snapshots. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConnectorSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConnectorSnapshot]) -> list[StrictConnectorSnapshot]:
        matched: list[StrictConnectorSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_connector_snapshots(
    store: StrictConnectorSnapshotStore,
    query: StrictConnectorSnapshotQuery,
) -> list[StrictConnectorSnapshot]:
    return query.apply(store.list())


class StrictConnectorSnapshotModifier(Protocol):
    """One step of the strict connector snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float: ...


@dataclass
class CapStrictConnectorSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictConnectorSnapshotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedStrictConnectorSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelStrictConnectorSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictConnectorSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictConnectorSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConnectorSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictConnectorSnapshotEngine:
    """Runs the strict connector snapshot steps in order and keeps a trace of each."""

    steps: list[StrictConnectorSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictConnectorSnapshot) -> float:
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

    def evaluate_all(self, items: list[StrictConnectorSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_connector_snapshot_engine(flags: Registry) -> StrictConnectorSnapshotEngine:
    return StrictConnectorSnapshotEngine(
        steps=[CapStrictConnectorSnapshotAdjuster(cap=10496.0), StrictConnectorSnapshotGraceDaysOffsetAdjuster(weight=0.27), FlaggedStrictConnectorSnapshotAdjuster(flags=flags, flag="strict-connector-snapshot-seasonal", percent=-8.3), ChannelStrictConnectorSnapshotAdjuster(factors={"north": 0.95}), TieredStrictConnectorSnapshotAdjuster(bounds=[1107.0, 3717.0, 8359.0], rates=[0.86, 1.16, 1.16]), MinimumStrictConnectorSnapshotAdjuster(minimum=20.3)],
        trace=[],
        floor=4.0,
        ceiling=54749.7,
    )


@dataclass
class StrictConnectorSnapshotView:
    """How screens and exports show a strict connector snapshot."""

    code: str
    title_text: str
    grace_days: str
    archived_text: str
    channel_text: str
    source: str
    status_label: str


def to_strict_connector_snapshot_view(item: StrictConnectorSnapshot) -> StrictConnectorSnapshotView:
    return StrictConnectorSnapshotView(
        code=truncate(item.code, 120),
        title_text=item.title,
        grace_days=str(item.grace_days),
        archived_text=f"{item.archived}",
        channel_text=item.channel,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_strict_connector_snapshot_views(items: list[StrictConnectorSnapshot]) -> list[StrictConnectorSnapshotView]:
    views: list[StrictConnectorSnapshotView] = []
    for item in items:
        views.append(to_strict_connector_snapshot_view(item))
    return views


def sum_strict_connector_snapshot_view(view: StrictConnectorSnapshotView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class StrictConnectorSnapshotReport:
    """Totals of strict connector snapshots by channel."""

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


def build_strict_connector_snapshot_report(
    title: str,
    items: list[StrictConnectorSnapshot],
    clock: Clock,
) -> StrictConnectorSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictConnectorSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConnectorSnapshotDesk:
    """Moves strict connector snapshots through their life cycle and keeps a journal of what it did."""

    store: StrictConnectorSnapshotStore
    validator: StrictConnectorSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: StrictConnectorSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConnectorSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConnectorSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict connector snapshot {code} not found")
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


def new_strict_connector_snapshot_desk(
    store: StrictConnectorSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> StrictConnectorSnapshotDesk:
    return StrictConnectorSnapshotDesk(
        store=store,
        validator=default_strict_connector_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_connector_snapshot_engine(flags),
    )


def strict_connector_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_strict_connector_snapshot_code(code: str) -> str:
    """Puts a strict connector snapshot code in its canonical SCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCS-"):
        return clean
    return f"SCS-{clean.replace(' ', '-')}"
