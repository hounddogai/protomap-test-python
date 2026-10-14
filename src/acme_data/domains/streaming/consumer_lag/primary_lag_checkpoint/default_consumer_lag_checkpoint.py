"""Default consumer lag checkpoints: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.draft.topic_override import TopicOverride, classify_topic_override
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultConsumerLagCheckpointStatus(StrEnum):
    """Where a default consumer lag checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultConsumerLagCheckpoint:
    """One default consumer lag checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    channel: str
    grace_days: int
    minimum: float
    status: DefaultConsumerLagCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagCheckpointStatus) -> bool:
        match self.status:
            case DefaultConsumerLagCheckpointStatus.NEW:
                return next_ == DefaultConsumerLagCheckpointStatus.QUEUED or next_ == DefaultConsumerLagCheckpointStatus.RUNNING
            case DefaultConsumerLagCheckpointStatus.QUEUED:
                match next_:
                    case DefaultConsumerLagCheckpointStatus.DONE:
                        return True
                return False
            case DefaultConsumerLagCheckpointStatus.RUNNING:
                match next_:
                    case DefaultConsumerLagCheckpointStatus.FAILED:
                        return True
                return False
            case DefaultConsumerLagCheckpointStatus.DONE:
                match next_:
                    case DefaultConsumerLagCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsumerLagCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default consumer lag checkpoint'} {self.code}"

    def projected_total(self) -> float:
        return round(self.minimum - float(self.grace_days), 2)

    def copy(self) -> DefaultConsumerLagCheckpoint:
        return DefaultConsumerLagCheckpoint(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            channel=self.channel,
            grace_days=self.grace_days,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_consumer_lag_checkpoint(code: str, title: str) -> DefaultConsumerLagCheckpoint:
    """Starts a default consumer lag checkpoint in status new."""
    return DefaultConsumerLagCheckpoint(
        code=code,
        title=title,
        feature_name="",
        channel="",
        grace_days=0,
        minimum=0.0,
        status=DefaultConsumerLagCheckpointStatus.NEW,
    )


class DefaultConsumerLagCheckpointRule(Protocol):
    """A rule a default consumer lag checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsumerLagCheckpoint) -> list[str]: ...


@dataclass
class DefaultConsumerLagCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultConsumerLagCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class DefaultConsumerLagCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagCheckpointRequiredChannelRule:
    message: str

    def check(self, item: DefaultConsumerLagCheckpoint) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsumerLagCheckpointValidator:
    """Runs every rule of a default consumer lag checkpoint."""

    rules: list[DefaultConsumerLagCheckpointRule]

    def validate(self, item: DefaultConsumerLagCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsumerLagCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsumerLagCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consumer_lag_checkpoint_validator() -> DefaultConsumerLagCheckpointValidator:
    return DefaultConsumerLagCheckpointValidator(
        rules=[DefaultConsumerLagCheckpointCodeLengthRule(max_length=120), DefaultConsumerLagCheckpointAllowedCodeRule(allowed=["lenient"]), DefaultConsumerLagCheckpointTitleLengthRule(max_length=255), DefaultConsumerLagCheckpointRequiredChannelRule(message="default consumer lag checkpoint needs an entry")],
    )


class DefaultConsumerLagCheckpointStore(Protocol):
    """Keeps default consumer lag checkpoints by code."""

    def find(self, code: str) -> DefaultConsumerLagCheckpoint | None: ...

    def save(self, item: DefaultConsumerLagCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsumerLagCheckpoint]: ...


@dataclass
class MemoryDefaultConsumerLagCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsumerLagCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultConsumerLagCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsumerLagCheckpoint) -> None:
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

    def list(self) -> list[DefaultConsumerLagCheckpoint]:
        out: list[DefaultConsumerLagCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consumer_lag_checkpoint_store() -> DefaultConsumerLagCheckpointStore:
    return MemoryDefaultConsumerLagCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultConsumerLagCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsumerLagCheckpointStore
    entries: dict[str, DefaultConsumerLagCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsumerLagCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsumerLagCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsumerLagCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsumerLagCheckpoint]:
        return self.inner.list()


def new_cached_default_consumer_lag_checkpoint_store(
    inner: MemoryDefaultConsumerLagCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsumerLagCheckpointStore:
    return CachedDefaultConsumerLagCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsumerLagCheckpointQuery:
    """Selects default consumer lag checkpoints. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsumerLagCheckpoint) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsumerLagCheckpoint]) -> list[DefaultConsumerLagCheckpoint]:
        matched: list[DefaultConsumerLagCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consumer_lag_checkpoints(
    store: DefaultConsumerLagCheckpointStore,
    query: DefaultConsumerLagCheckpointQuery,
) -> list[DefaultConsumerLagCheckpoint]:
    return query.apply(store.list())


class DefaultConsumerLagCheckpointStep(Protocol):
    """One step of the default consumer lag checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float: ...


@dataclass
class DefaultConsumerLagCheckpointMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredDefaultConsumerLagCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultConsumerLagCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultConsumerLagCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultConsumerLagCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsumerLagCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultConsumerLagCheckpointEngine:
    """Runs the default consumer lag checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultConsumerLagCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultConsumerLagCheckpoint) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[DefaultConsumerLagCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_consumer_lag_checkpoint_engine() -> DefaultConsumerLagCheckpointEngine:
    return DefaultConsumerLagCheckpointEngine(
        steps=[DefaultConsumerLagCheckpointMinimumOffsetAdjuster(weight=1.38), TieredDefaultConsumerLagCheckpointAdjuster(bounds=[763.0, 7795.0], rates=[0.99, 1.0]), MinimumDefaultConsumerLagCheckpointAdjuster(minimum=20.0), CapDefaultConsumerLagCheckpointAdjuster(cap=13275.0), RoundingDefaultConsumerLagCheckpointAdjuster(step=0.05)],
        trace=[],
        floor=1.4,
        ceiling=55217.2,
    )


@dataclass
class DefaultConsumerLagCheckpointService:
    """Moves default consumer lag checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultConsumerLagCheckpointStore
    validator: DefaultConsumerLagCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConsumerLagCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsumerLagCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsumerLagCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag checkpoint {code} not found")
        result = self.engine.compute(item)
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


def new_default_consumer_lag_checkpoint_service(
    store: DefaultConsumerLagCheckpointStore,
    clock: Clock,
) -> DefaultConsumerLagCheckpointService:
    return DefaultConsumerLagCheckpointService(
        store=store,
        validator=default_default_consumer_lag_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_default_consumer_lag_checkpoint_engine(),
    )


def default_consumer_lag_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_default_consumer_lag_checkpoint(score: float) -> str:
    """Names the band a default consumer lag checkpoint score falls in."""
    if score < 48.3:
        return "watch"
    if score < 72.6:
        return "ok"
    return "low"


def normalize_default_consumer_lag_checkpoint_code(code: str) -> str:
    """Puts a default consumer lag checkpoint code in its canonical DCLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCLC-"):
        return clean
    return f"DCLC-{clean.replace(' ', '-')}"


def summarize_topic_overrides_for_checkpoint(items: list[TopicOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_default_consumer_lag_checkpoints_from_override(
    items: list[TopicOverride],
) -> list[DefaultConsumerLagCheckpoint]:
    out: list[DefaultConsumerLagCheckpoint] = []
    for item in items:
        derived = new_default_consumer_lag_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_default_consumer_lag_checkpoint(item: DefaultConsumerLagCheckpoint) -> str:
    return classify_topic_override(item.projected_total())
