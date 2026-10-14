"""Rolling consumer lag checkpoints: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_digest.fallback_replay_adjustment import (
    fallback_replay_adjustment_weight,
)
from acme_data.domains.streaming.replay.replay_digest.pending_replay_reservation import PendingReplayReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingConsumerLagCheckpointStatus(StrEnum):
    """Where a rolling consumer lag checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingConsumerLagCheckpoint:
    """A rolling consumer lag checkpoint as the consumer lag team keeps it."""

    code: str
    name: str
    margin: float
    model_id: str
    window_days: int
    grace_days: int
    phone: str
    reviewer: str
    quantity: int
    threshold: float
    status: RollingConsumerLagCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagCheckpointStatus) -> bool:
        match self.status:
            case RollingConsumerLagCheckpointStatus.REQUESTED:
                match next_:
                    case RollingConsumerLagCheckpointStatus.GRANTED | RollingConsumerLagCheckpointStatus.EXPIRED:
                        return True
                return False
            case RollingConsumerLagCheckpointStatus.GRANTED:
                match next_:
                    case RollingConsumerLagCheckpointStatus.REVOKED | RollingConsumerLagCheckpointStatus.EXPIRED:
                        return True
                return False
            case RollingConsumerLagCheckpointStatus.REVOKED:
                match next_:
                    case RollingConsumerLagCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(self.margin + float(self.grace_days), 2)

    def copy(self) -> RollingConsumerLagCheckpoint:
        return RollingConsumerLagCheckpoint(
            code=self.code,
            name=self.name,
            margin=self.margin,
            model_id=self.model_id,
            window_days=self.window_days,
            grace_days=self.grace_days,
            phone=self.phone,
            reviewer=self.reviewer,
            quantity=self.quantity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_consumer_lag_checkpoint(code: str, name: str) -> RollingConsumerLagCheckpoint:
    """Starts a rolling consumer lag checkpoint in status requested."""
    return RollingConsumerLagCheckpoint(
        code=code,
        name=name,
        margin=0.0,
        model_id="",
        window_days=0,
        grace_days=0,
        phone="",
        reviewer="",
        quantity=0,
        threshold=0.0,
        status=RollingConsumerLagCheckpointStatus.REQUESTED,
    )


class RollingConsumerLagCheckpointRule(Protocol):
    """A rule a rolling consumer lag checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsumerLagCheckpoint) -> list[str]: ...


@dataclass
class RollingConsumerLagCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: RollingConsumerLagCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsumerLagCheckpointRequiredCodeRule:
    message: str

    def check(self, item: RollingConsumerLagCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsumerLagCheckpoint) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RollingConsumerLagCheckpointValidator:
    """Runs every rule of a rolling consumer lag checkpoint."""

    rules: list[RollingConsumerLagCheckpointRule]

    def validate(self, item: RollingConsumerLagCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingConsumerLagCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsumerLagCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consumer_lag_checkpoint_validator() -> RollingConsumerLagCheckpointValidator:
    return RollingConsumerLagCheckpointValidator(
        rules=[RollingConsumerLagCheckpointCodeLengthRule(max_length=80), RollingConsumerLagCheckpointRequiredCodeRule(message="rolling consumer lag checkpoint needs a value"), RollingConsumerLagCheckpointQuantityRangeRule(min=1000, max=1000)],
    )


class RollingConsumerLagCheckpointStore(Protocol):
    """Keeps rolling consumer lag checkpoints by code."""

    def find(self, code: str) -> RollingConsumerLagCheckpoint | None: ...

    def save(self, item: RollingConsumerLagCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsumerLagCheckpoint]: ...


@dataclass
class MemoryRollingConsumerLagCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsumerLagCheckpoint]
    order: list[str]

    def find(self, code: str) -> RollingConsumerLagCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsumerLagCheckpoint) -> None:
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

    def list(self) -> list[RollingConsumerLagCheckpoint]:
        out: list[RollingConsumerLagCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consumer_lag_checkpoint_store() -> RollingConsumerLagCheckpointStore:
    return MemoryRollingConsumerLagCheckpointStore(items={}, order=[])


@dataclass
class CachedRollingConsumerLagCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsumerLagCheckpointStore
    entries: dict[str, RollingConsumerLagCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsumerLagCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsumerLagCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsumerLagCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsumerLagCheckpoint]:
        return self.inner.list()


def new_cached_rolling_consumer_lag_checkpoint_store(
    inner: MemoryRollingConsumerLagCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RollingConsumerLagCheckpointStore:
    return CachedRollingConsumerLagCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsumerLagCheckpointQuery:
    """Selects rolling consumer lag checkpoints. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsumerLagCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsumerLagCheckpoint]) -> list[RollingConsumerLagCheckpoint]:
        matched: list[RollingConsumerLagCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consumer_lag_checkpoints(
    store: RollingConsumerLagCheckpointStore,
    query: RollingConsumerLagCheckpointQuery,
) -> list[RollingConsumerLagCheckpoint]:
    return query.apply(store.list())


class RollingConsumerLagCheckpointModifier(Protocol):
    """One step of the rolling consumer lag checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedRollingConsumerLagCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingConsumerLagCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingConsumerLagCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingConsumerLagCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingConsumerLagCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingConsumerLagCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingConsumerLagCheckpointEngine:
    """Runs the rolling consumer lag checkpoint steps in order and keeps a trace of each."""

    steps: list[RollingConsumerLagCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingConsumerLagCheckpoint) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConsumerLagCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_consumer_lag_checkpoint_engine(flags: Registry) -> RollingConsumerLagCheckpointEngine:
    return RollingConsumerLagCheckpointEngine(
        steps=[FlaggedRollingConsumerLagCheckpointAdjuster(flags=flags, flag="rolling-consumer-lag-checkpoint-global", percent=-0.4), RoundingRollingConsumerLagCheckpointAdjuster(step=0.05), TieredRollingConsumerLagCheckpointAdjuster(bounds=[5865.0, 6604.0, 7563.0, 8920.0], rates=[1.05, 1.12, 0.89, 0.91]), MinimumRollingConsumerLagCheckpointAdjuster(minimum=27.2), CapRollingConsumerLagCheckpointAdjuster(cap=15923.0)],
        trace=[],
        floor=0.8,
        ceiling=38806.3,
    )


@dataclass
class RollingConsumerLagCheckpointView:
    """How screens and exports show a rolling consumer lag checkpoint."""

    code: str
    name: str
    margin_text: str
    model_id: str
    window_days: str
    grace_days_text: str
    phone_text: str
    reviewer: str
    quantity: str
    threshold: str
    status_label: str


def to_rolling_consumer_lag_checkpoint_view(item: RollingConsumerLagCheckpoint) -> RollingConsumerLagCheckpointView:
    return RollingConsumerLagCheckpointView(
        code=item.code,
        name=truncate(item.name, 40),
        margin_text=format(item.margin, ".2f"),
        model_id=item.model_id,
        window_days=str(item.window_days),
        grace_days_text=str(item.grace_days),
        phone_text=item.phone,
        reviewer=truncate(item.reviewer, 64),
        quantity=str(item.quantity),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_consumer_lag_checkpoint_views(
    items: list[RollingConsumerLagCheckpoint],
) -> list[RollingConsumerLagCheckpointView]:
    views: list[RollingConsumerLagCheckpointView] = []
    for item in items:
        views.append(to_rolling_consumer_lag_checkpoint_view(item))
    return views


def sum_rolling_consumer_lag_checkpoint_view(view: RollingConsumerLagCheckpointView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_window_days = int(view.window_days)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_margin + float(parsed_window_days) + float(parsed_grace_days)


@dataclass
class RollingConsumerLagCheckpointWorkflow:
    """Moves rolling consumer lag checkpoints through their life cycle and keeps a journal of what it did."""

    store: RollingConsumerLagCheckpointStore
    validator: RollingConsumerLagCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: RollingConsumerLagCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConsumerLagCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConsumerLagCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag checkpoint {code} not found")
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


def new_rolling_consumer_lag_checkpoint_workflow(
    store: RollingConsumerLagCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> RollingConsumerLagCheckpointWorkflow:
    return RollingConsumerLagCheckpointWorkflow(
        store=store,
        validator=default_rolling_consumer_lag_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_consumer_lag_checkpoint_engine(flags),
    )


def merge_rolling_consumer_lag_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_consumer_lag_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_consumer_lag_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-consumer-lag-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_consumer_lag_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_pending_replay_reservations_for_checkpoint(items: list[PendingReplayReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_consumer_lag_checkpoints_from_reservation(
    items: list[PendingReplayReservation],
) -> list[RollingConsumerLagCheckpoint]:
    out: list[RollingConsumerLagCheckpoint] = []
    for item in items:
        derived = new_rolling_consumer_lag_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_rolling_consumer_lag_checkpoint(item: RollingConsumerLagCheckpoint) -> float:
    return fallback_replay_adjustment_weight(1, True)
