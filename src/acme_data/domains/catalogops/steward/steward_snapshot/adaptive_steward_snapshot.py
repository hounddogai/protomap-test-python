"""Adaptive steward snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveStewardSnapshotStatus(StrEnum):
    """Where a adaptive steward snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveStewardSnapshot:
    """A adaptive steward snapshot as the steward team keeps it."""

    code: str
    name: str
    channel: str
    amount: float
    owner_id: str
    grace_days: int
    external_ref: str
    floor_value: float
    status: AdaptiveStewardSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStewardSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStewardSnapshotStatus) -> bool:
        match self.status:
            case AdaptiveStewardSnapshotStatus.CREATED:
                return next_ == AdaptiveStewardSnapshotStatus.RETIRED
            case AdaptiveStewardSnapshotStatus.VALIDATED:
                match next_:
                    case AdaptiveStewardSnapshotStatus.PUBLISHED | AdaptiveStewardSnapshotStatus.RETIRED:
                        return True
                return False
            case AdaptiveStewardSnapshotStatus.PUBLISHED:
                return next_ == AdaptiveStewardSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveStewardSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive steward snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) - self.amount, 2)

    def copy(self) -> AdaptiveStewardSnapshot:
        return AdaptiveStewardSnapshot(
            code=self.code,
            name=self.name,
            channel=self.channel,
            amount=self.amount,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_steward_snapshot(code: str, name: str) -> AdaptiveStewardSnapshot:
    """Starts a adaptive steward snapshot in status created."""
    return AdaptiveStewardSnapshot(
        code=code,
        name=name,
        channel="",
        amount=0.0,
        owner_id="",
        grace_days=0,
        external_ref="",
        floor_value=0.0,
        status=AdaptiveStewardSnapshotStatus.CREATED,
    )


class AdaptiveStewardSnapshotRule(Protocol):
    """A rule a adaptive steward snapshot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStewardSnapshot) -> list[str]: ...


@dataclass
class AdaptiveStewardSnapshotRequiredOwnerIdRule:
    message: str

    def check(self, item: AdaptiveStewardSnapshot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStewardSnapshotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveStewardSnapshot) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveStewardSnapshotChannelLengthRule:
    max_length: int

    def check(self, item: AdaptiveStewardSnapshot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStewardSnapshotOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveStewardSnapshot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStewardSnapshotValidator:
    """Runs every rule of a adaptive steward snapshot."""

    rules: list[AdaptiveStewardSnapshotRule]

    def validate(self, item: AdaptiveStewardSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveStewardSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStewardSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_steward_snapshot_validator() -> AdaptiveStewardSnapshotValidator:
    return AdaptiveStewardSnapshotValidator(
        rules=[AdaptiveStewardSnapshotRequiredOwnerIdRule(message="adaptive steward snapshot needs this field"), AdaptiveStewardSnapshotFloorValueRangeRule(min=2.1, max=4637.6), AdaptiveStewardSnapshotChannelLengthRule(max_length=86400), AdaptiveStewardSnapshotOwnerIdLengthRule(max_length=16)],
    )


class AdaptiveStewardSnapshotStore(Protocol):
    """Keeps adaptive steward snapshots by code."""

    def find(self, code: str) -> AdaptiveStewardSnapshot | None: ...

    def save(self, item: AdaptiveStewardSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStewardSnapshot]: ...


@dataclass
class MemoryAdaptiveStewardSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStewardSnapshot]
    order: list[str]

    def find(self, code: str) -> AdaptiveStewardSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStewardSnapshot) -> None:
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

    def list(self) -> list[AdaptiveStewardSnapshot]:
        out: list[AdaptiveStewardSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_steward_snapshot_store() -> AdaptiveStewardSnapshotStore:
    return MemoryAdaptiveStewardSnapshotStore(items={}, order=[])


@dataclass
class CachedAdaptiveStewardSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStewardSnapshotStore
    entries: dict[str, AdaptiveStewardSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStewardSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStewardSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStewardSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStewardSnapshot]:
        return self.inner.list()


def new_cached_adaptive_steward_snapshot_store(
    inner: MemoryAdaptiveStewardSnapshotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStewardSnapshotStore:
    return CachedAdaptiveStewardSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStewardSnapshotQuery:
    """Selects adaptive steward snapshots. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStewardSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStewardSnapshot]) -> list[AdaptiveStewardSnapshot]:
        matched: list[AdaptiveStewardSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_steward_snapshots(
    store: AdaptiveStewardSnapshotStore,
    query: AdaptiveStewardSnapshotQuery,
) -> list[AdaptiveStewardSnapshot]:
    return query.apply(store.list())


class AdaptiveStewardSnapshotStep(Protocol):
    """One step of the adaptive steward snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float: ...


@dataclass
class PercentAdaptiveStewardSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveStewardSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveStewardSnapshotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class MinimumAdaptiveStewardSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveStewardSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveStewardSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveStewardSnapshotEngine:
    """Runs the adaptive steward snapshot steps in order and keeps a trace of each."""

    steps: list[AdaptiveStewardSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveStewardSnapshot) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[AdaptiveStewardSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_steward_snapshot_engine() -> AdaptiveStewardSnapshotEngine:
    return AdaptiveStewardSnapshotEngine(
        steps=[PercentAdaptiveStewardSnapshotAdjuster(percent=-1.6), RoundingAdaptiveStewardSnapshotAdjuster(step=0.05), AdaptiveStewardSnapshotGraceDaysOffsetAdjuster(weight=0.9), MinimumAdaptiveStewardSnapshotAdjuster(minimum=37.5), TieredAdaptiveStewardSnapshotAdjuster(bounds=[856.0, 937.0, 1987.0, 5001.0], rates=[1.15, 1.03, 1.13, 1.02])],
        trace=[],
        floor=0.4,
        ceiling=77595.1,
    )


@dataclass
class AdaptiveStewardSnapshotView:
    """How screens and exports show a adaptive steward snapshot."""

    code_text: str
    name: str
    channel_text: str
    amount: str
    owner_id_text: str
    grace_days_text: str
    external_ref: str
    floor_value: str
    status_label: str


def to_adaptive_steward_snapshot_view(item: AdaptiveStewardSnapshot) -> AdaptiveStewardSnapshotView:
    return AdaptiveStewardSnapshotView(
        code_text=item.code,
        name=truncate(item.name, 80),
        channel_text=truncate(item.channel, 120),
        amount=format(item.amount, ".2f"),
        owner_id_text=item.owner_id,
        grace_days_text=str(item.grace_days),
        external_ref=item.external_ref,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_steward_snapshot_views(items: list[AdaptiveStewardSnapshot]) -> list[AdaptiveStewardSnapshotView]:
    views: list[AdaptiveStewardSnapshotView] = []
    for item in items:
        views.append(to_adaptive_steward_snapshot_view(item))
    return views


def sum_adaptive_steward_snapshot_view(view: AdaptiveStewardSnapshotView) -> float:
    parsed_amount = float(view.amount)
    parsed_grace_days = int(view.grace_days_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_amount + float(parsed_grace_days) + parsed_floor_value


@dataclass
class AdaptiveStewardSnapshotReport:
    """Totals of adaptive steward snapshots by channel."""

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


def build_adaptive_steward_snapshot_report(
    title: str,
    items: list[AdaptiveStewardSnapshot],
    clock: Clock,
) -> AdaptiveStewardSnapshotReport:
    groups: dict[str, list[AdaptiveStewardSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveStewardSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveStewardSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveStewardSnapshotManager:
    """Moves adaptive steward snapshots through their life cycle and keeps a journal of what it did."""

    store: AdaptiveStewardSnapshotStore
    validator: AdaptiveStewardSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveStewardSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveStewardSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveStewardSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward snapshot {code} not found")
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


def new_adaptive_steward_snapshot_manager(
    store: AdaptiveStewardSnapshotStore,
    clock: Clock,
) -> AdaptiveStewardSnapshotManager:
    return AdaptiveStewardSnapshotManager(
        store=store,
        validator=default_adaptive_steward_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_steward_snapshot_engine(),
    )


def adaptive_steward_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_steward_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-steward-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
