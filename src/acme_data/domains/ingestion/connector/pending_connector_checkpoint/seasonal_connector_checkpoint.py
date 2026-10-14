"""Seasonal connector checkpoints: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalConnectorCheckpointStatus(StrEnum):
    """Where a seasonal connector checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalConnectorCheckpoint:
    """A seasonal connector checkpoint as the connector team keeps it."""

    code: str
    label: str
    batch_size: int
    revision: int
    threshold: float
    description: str
    active: bool
    margin: float
    currency: str
    status: SeasonalConnectorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConnectorCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConnectorCheckpointStatus) -> bool:
        match self.status:
            case SeasonalConnectorCheckpointStatus.DRAFT:
                return next_ == SeasonalConnectorCheckpointStatus.SUSPENDED or next_ == SeasonalConnectorCheckpointStatus.CLOSED
            case SeasonalConnectorCheckpointStatus.PENDING:
                return next_ == SeasonalConnectorCheckpointStatus.SUSPENDED
            case SeasonalConnectorCheckpointStatus.ACTIVE:
                match next_:
                    case SeasonalConnectorCheckpointStatus.SUSPENDED | SeasonalConnectorCheckpointStatus.CLOSED:
                        return True
                return False
            case SeasonalConnectorCheckpointStatus.SUSPENDED:
                return next_ == SeasonalConnectorCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalConnectorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal connector checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.margin - float(self.revision), 2)

    def copy(self) -> SeasonalConnectorCheckpoint:
        return SeasonalConnectorCheckpoint(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            revision=self.revision,
            threshold=self.threshold,
            description=self.description,
            active=self.active,
            margin=self.margin,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_connector_checkpoint(code: str, label: str) -> SeasonalConnectorCheckpoint:
    """Starts a seasonal connector checkpoint in status draft."""
    return SeasonalConnectorCheckpoint(
        code=code,
        label=label,
        batch_size=0,
        revision=0,
        threshold=0.0,
        description="",
        active=False,
        margin=0.0,
        currency="",
        status=SeasonalConnectorCheckpointStatus.DRAFT,
    )


class SeasonalConnectorCheckpointRule(Protocol):
    """A rule a seasonal connector checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]: ...


@dataclass
class SeasonalConnectorCheckpointCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorCheckpointRequiredLabelRule:
    message: str

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConnectorCheckpointValidator:
    """Runs every rule of a seasonal connector checkpoint."""

    rules: list[SeasonalConnectorCheckpointRule]

    def validate(self, item: SeasonalConnectorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConnectorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConnectorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_connector_checkpoint_validator() -> SeasonalConnectorCheckpointValidator:
    return SeasonalConnectorCheckpointValidator(
        rules=[SeasonalConnectorCheckpointCurrencyLengthRule(max_length=16), SeasonalConnectorCheckpointRequiredLabelRule(message="seasonal connector checkpoint needs an entry"), SeasonalConnectorCheckpointLabelLengthRule(max_length=86400), SeasonalConnectorCheckpointRequiredDescriptionRule(message="seasonal connector checkpoint needs an entry"), SeasonalConnectorCheckpointRevisionRangeRule(min=1000, max=86400)],
    )


class SeasonalConnectorCheckpointStore(Protocol):
    """Keeps seasonal connector checkpoints by code."""

    def find(self, code: str) -> SeasonalConnectorCheckpoint | None: ...

    def save(self, item: SeasonalConnectorCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConnectorCheckpoint]: ...


@dataclass
class MemorySeasonalConnectorCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConnectorCheckpoint]
    order: list[str]

    def find(self, code: str) -> SeasonalConnectorCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConnectorCheckpoint) -> None:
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

    def list(self) -> list[SeasonalConnectorCheckpoint]:
        out: list[SeasonalConnectorCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_connector_checkpoint_store() -> SeasonalConnectorCheckpointStore:
    return MemorySeasonalConnectorCheckpointStore(items={}, order=[])


@dataclass
class CachedSeasonalConnectorCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConnectorCheckpointStore
    entries: dict[str, SeasonalConnectorCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConnectorCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConnectorCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConnectorCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConnectorCheckpoint]:
        return self.inner.list()


def new_cached_seasonal_connector_checkpoint_store(
    inner: MemorySeasonalConnectorCheckpointStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConnectorCheckpointStore:
    return CachedSeasonalConnectorCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConnectorCheckpointQuery:
    """Selects seasonal connector checkpoints. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConnectorCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConnectorCheckpoint]) -> list[SeasonalConnectorCheckpoint]:
        matched: list[SeasonalConnectorCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_connector_checkpoints(
    store: SeasonalConnectorCheckpointStore,
    query: SeasonalConnectorCheckpointQuery,
) -> list[SeasonalConnectorCheckpoint]:
    return query.apply(store.list())


class SeasonalConnectorCheckpointStep(Protocol):
    """One step of the seasonal connector checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConnectorCheckpoint, value: float) -> float: ...


@dataclass
class PercentSeasonalConnectorCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConnectorCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalConnectorCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalConnectorCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalConnectorCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalConnectorCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalConnectorCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConnectorCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConnectorCheckpointEngine:
    """Runs the seasonal connector checkpoint steps in order and keeps a trace of each."""

    steps: list[SeasonalConnectorCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalConnectorCheckpoint) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[SeasonalConnectorCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_connector_checkpoint_engine(flags: Registry) -> SeasonalConnectorCheckpointEngine:
    return SeasonalConnectorCheckpointEngine(
        steps=[PercentSeasonalConnectorCheckpointAdjuster(percent=11.2), CapSeasonalConnectorCheckpointAdjuster(cap=3657.0), RoundingSeasonalConnectorCheckpointAdjuster(step=0.05), FlaggedSeasonalConnectorCheckpointAdjuster(flags=flags, flag="seasonal-connector-checkpoint-legacy", percent=2.8)],
        trace=[],
        floor=4.9,
        ceiling=29039.5,
    )


def merge_seasonal_connector_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_connector_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-connector-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_connector_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_seasonal_connector_checkpoint_code(code: str) -> str:
    """Puts a seasonal connector checkpoint code in its canonical SCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCC-"):
        return clean
    return f"SCC-{clean.replace(' ', '-')}"
