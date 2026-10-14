"""Variant snapshots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class VariantSnapshotStatus(StrEnum):
    """Where a variant snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class VariantSnapshot:
    """The record of a variant snapshot and its current status."""

    code: str
    title: str
    amount: float
    owner_id: str
    channel: str
    sample_rate: float
    ceiling: float
    status: VariantSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: VariantSnapshotStatus) -> bool:
        match self.status:
            case VariantSnapshotStatus.OPEN:
                return next_ == VariantSnapshotStatus.RESOLVED or next_ == VariantSnapshotStatus.REOPENED
            case VariantSnapshotStatus.IN_REVIEW:
                return next_ == VariantSnapshotStatus.ARCHIVED
            case VariantSnapshotStatus.RESOLVED:
                return next_ == VariantSnapshotStatus.REOPENED or next_ == VariantSnapshotStatus.ARCHIVED
            case VariantSnapshotStatus.REOPENED:
                return next_ == VariantSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: VariantSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.ceiling * self.amount, 2)

    def copy(self) -> VariantSnapshot:
        return VariantSnapshot(
            code=self.code,
            title=self.title,
            amount=self.amount,
            owner_id=self.owner_id,
            channel=self.channel,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_snapshot(code: str, title: str) -> VariantSnapshot:
    """Starts a variant snapshot in status open."""
    return VariantSnapshot(
        code=code,
        title=title,
        amount=0.0,
        owner_id="",
        channel="",
        sample_rate=0.0,
        ceiling=0.0,
        status=VariantSnapshotStatus.OPEN,
    )


class VariantSnapshotRule(Protocol):
    """A rule a variant snapshot must pass. Check returns its problems, or none."""

    def check(self, item: VariantSnapshot) -> list[str]: ...


@dataclass
class VariantSnapshotRequiredTitleRule:
    message: str

    def check(self, item: VariantSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: VariantSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantSnapshotAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: VariantSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is above maximum"]
        return []


@dataclass
class VariantSnapshotValidator:
    """Runs every rule of a variant snapshot."""

    rules: list[VariantSnapshotRule]

    def validate(self, item: VariantSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_snapshot_validator() -> VariantSnapshotValidator:
    return VariantSnapshotValidator(
        rules=[VariantSnapshotRequiredTitleRule(message="variant snapshot needs an entry"), VariantSnapshotCodePrefixRule(prefix="Q"), VariantSnapshotAllowedOwnerIdRule(allowed=[])],
    )


class VariantSnapshotStore(Protocol):
    """Keeps variant snapshots by code."""

    def find(self, code: str) -> VariantSnapshot | None: ...

    def save(self, item: VariantSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantSnapshot]: ...


@dataclass
class MemoryVariantSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantSnapshot]
    order: list[str]

    def find(self, code: str) -> VariantSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantSnapshot) -> None:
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

    def list(self) -> list[VariantSnapshot]:
        out: list[VariantSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_snapshot_store() -> VariantSnapshotStore:
    return MemoryVariantSnapshotStore(items={}, order=[])


@dataclass
class CachedVariantSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantSnapshotStore
    entries: dict[str, VariantSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantSnapshot]:
        return self.inner.list()


def new_cached_variant_snapshot_store(
    inner: MemoryVariantSnapshotStore,
    ttl: int,
    clock: Clock,
) -> VariantSnapshotStore:
    return CachedVariantSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantSnapshotQuery:
    """Selects variant snapshots. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantSnapshot]) -> list[VariantSnapshot]:
        matched: list[VariantSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_snapshots(store: VariantSnapshotStore, query: VariantSnapshotQuery) -> list[VariantSnapshot]:
    return query.apply(store.list())


class VariantSnapshotStep(Protocol):
    """One step of the variant snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantSnapshot, value: float) -> float: ...


@dataclass
class MinimumVariantSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentVariantSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantSnapshotSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: VariantSnapshot, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedVariantSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantSnapshotEngine:
    """Runs the variant snapshot steps in order and keeps a trace of each."""

    steps: list[VariantSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantSnapshot) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[VariantSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_snapshot_engine(flags: Registry) -> VariantSnapshotEngine:
    return VariantSnapshotEngine(
        steps=[MinimumVariantSnapshotAdjuster(minimum=6.6), PercentVariantSnapshotAdjuster(percent=17.5), VariantSnapshotSampleRateOffsetAdjuster(weight=0.29), FlaggedVariantSnapshotAdjuster(flags=flags, flag="variant-snapshot-strict", percent=-8.3)],
        trace=[],
        floor=4.6,
        ceiling=51932.1,
    )


@dataclass
class VariantSnapshotView:
    """How screens and exports show a variant snapshot."""

    code_text: str
    title: str
    amount: str
    owner_id: str
    channel_text: str
    sample_rate: str
    ceiling_text: str
    status_label: str


def to_variant_snapshot_view(item: VariantSnapshot) -> VariantSnapshotView:
    return VariantSnapshotView(
        code_text=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        owner_id=item.owner_id,
        channel_text=truncate(item.channel, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_snapshot_views(items: list[VariantSnapshot]) -> list[VariantSnapshotView]:
    views: list[VariantSnapshotView] = []
    for item in items:
        views.append(to_variant_snapshot_view(item))
    return views


def sum_variant_snapshot_view(view: VariantSnapshotView) -> float:
    parsed_amount = float(view.amount)
    parsed_sample_rate = float(view.sample_rate)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_amount + parsed_sample_rate + parsed_ceiling


@dataclass
class VariantSnapshotWorkflow:
    """Moves variant snapshots through their life cycle and keeps a journal of what it did."""

    store: VariantSnapshotStore
    validator: VariantSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: VariantSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant snapshot {code} not found")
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


def new_variant_snapshot_workflow(
    store: VariantSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> VariantSnapshotWorkflow:
    return VariantSnapshotWorkflow(
        store=store,
        validator=default_variant_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_snapshot_engine(flags),
    )


def merge_variant_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def variant_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_variant_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def variant_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
