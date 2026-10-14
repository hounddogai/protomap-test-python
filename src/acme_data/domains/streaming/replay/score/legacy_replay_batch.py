"""Legacy replay batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyReplayBatchStatus(StrEnum):
    """Where a legacy replay batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyReplayBatch:
    """A legacy replay batch. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    pinned: bool
    checksum: str
    status: LegacyReplayBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyReplayBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyReplayBatchStatus) -> bool:
        match self.status:
            case LegacyReplayBatchStatus.CREATED:
                return next_ == LegacyReplayBatchStatus.PUBLISHED or next_ == LegacyReplayBatchStatus.RETIRED
            case LegacyReplayBatchStatus.VALIDATED:
                return next_ == LegacyReplayBatchStatus.PUBLISHED or next_ == LegacyReplayBatchStatus.RETIRED
            case LegacyReplayBatchStatus.PUBLISHED:
                match next_:
                    case LegacyReplayBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyReplayBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy replay batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> LegacyReplayBatch:
        return LegacyReplayBatch(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            pinned=self.pinned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_replay_batch(code: str, title: str) -> LegacyReplayBatch:
    """Starts a legacy replay batch in status created."""
    return LegacyReplayBatch(
        code=code,
        title=title,
        attempts=0,
        pinned=False,
        checksum="",
        status=LegacyReplayBatchStatus.CREATED,
    )


class LegacyReplayBatchRule(Protocol):
    """A rule a legacy replay batch must pass. Check returns its problems, or none."""

    def check(self, item: LegacyReplayBatch) -> list[str]: ...


@dataclass
class LegacyReplayBatchCodePrefixRule:
    prefix: str

    def check(self, item: LegacyReplayBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyReplayBatchPinnedGuardRule:
    limit: int

    def check(self, item: LegacyReplayBatch) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyReplayBatchAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyReplayBatch) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyReplayBatchRequiredCodeRule:
    message: str

    def check(self, item: LegacyReplayBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyReplayBatchTitleLengthRule:
    max_length: int

    def check(self, item: LegacyReplayBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyReplayBatchValidator:
    """Runs every rule of a legacy replay batch."""

    rules: list[LegacyReplayBatchRule]

    def validate(self, item: LegacyReplayBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyReplayBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyReplayBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_replay_batch_validator() -> LegacyReplayBatchValidator:
    return LegacyReplayBatchValidator(
        rules=[LegacyReplayBatchCodePrefixRule(prefix="REF"), LegacyReplayBatchPinnedGuardRule(limit=80), LegacyReplayBatchAttemptsRangeRule(min=16, max=120), LegacyReplayBatchRequiredCodeRule(message="legacy replay batch needs this field"), LegacyReplayBatchTitleLengthRule(max_length=64)],
    )


class LegacyReplayBatchStore(Protocol):
    """Keeps legacy replay batches by code."""

    def find(self, code: str) -> LegacyReplayBatch | None: ...

    def save(self, item: LegacyReplayBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyReplayBatch]: ...


@dataclass
class MemoryLegacyReplayBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyReplayBatch]
    order: list[str]

    def find(self, code: str) -> LegacyReplayBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyReplayBatch) -> None:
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

    def list(self) -> list[LegacyReplayBatch]:
        out: list[LegacyReplayBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_replay_batch_store() -> LegacyReplayBatchStore:
    return MemoryLegacyReplayBatchStore(items={}, order=[])


@dataclass
class CachedLegacyReplayBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyReplayBatchStore
    entries: dict[str, LegacyReplayBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyReplayBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyReplayBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyReplayBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyReplayBatch]:
        return self.inner.list()


def new_cached_legacy_replay_batch_store(
    inner: MemoryLegacyReplayBatchStore,
    ttl: int,
    clock: Clock,
) -> LegacyReplayBatchStore:
    return CachedLegacyReplayBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyReplayBatchQuery:
    """Selects legacy replay batches. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyReplayBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyReplayBatch]) -> list[LegacyReplayBatch]:
        matched: list[LegacyReplayBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_replay_batches(
    store: LegacyReplayBatchStore,
    query: LegacyReplayBatchQuery,
) -> list[LegacyReplayBatch]:
    return query.apply(store.list())


class LegacyReplayBatchModifier(Protocol):
    """One step of the legacy replay batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyReplayBatch, value: float) -> float: ...


@dataclass
class MinimumLegacyReplayBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyReplayBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyReplayBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyReplayBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleLegacyReplayBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyReplayBatchAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: LegacyReplayBatch, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class LegacyReplayBatchEngine:
    """Runs the legacy replay batch steps in order and keeps a trace of each."""

    steps: list[LegacyReplayBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyReplayBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyReplayBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_replay_batch_engine(flags: Registry) -> LegacyReplayBatchEngine:
    return LegacyReplayBatchEngine(
        steps=[MinimumLegacyReplayBatchAdjuster(minimum=0.4), CapLegacyReplayBatchAdjuster(cap=3506.0), TieredLegacyReplayBatchAdjuster(bounds=[1262.0, 3498.0, 3882.0, 8022.0], rates=[0.81, 0.88, 0.89, 0.89]), FlaggedLegacyReplayBatchAdjuster(flags=flags, flag="legacy-replay-batch-manual", percent=-0.7), TitleLegacyReplayBatchAdjuster(factors={"online": 1.13}), LegacyReplayBatchAttemptsOffsetAdjuster(weight=1.57)],
        trace=[],
        floor=1.1,
        ceiling=85863.5,
    )


@dataclass
class LegacyReplayBatchView:
    """How screens and exports show a legacy replay batch."""

    code: str
    title: str
    attempts: str
    pinned_text: str
    checksum: str
    status_label: str


def to_legacy_replay_batch_view(item: LegacyReplayBatch) -> LegacyReplayBatchView:
    return LegacyReplayBatchView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 64),
        attempts=str(item.attempts),
        pinned_text=f"{item.pinned}",
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_replay_batch_views(items: list[LegacyReplayBatch]) -> list[LegacyReplayBatchView]:
    views: list[LegacyReplayBatchView] = []
    for item in items:
        views.append(to_legacy_replay_batch_view(item))
    return views


def sum_legacy_replay_batch_view(view: LegacyReplayBatchView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class LegacyReplayBatchService:
    """Moves legacy replay batches through their life cycle and keeps a journal of what it did."""

    store: LegacyReplayBatchStore
    validator: LegacyReplayBatchValidator
    clock: Clock
    journal: list[str]
    engine: LegacyReplayBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyReplayBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyReplayBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay batch {code} not found")
        result = self.engine.run(item)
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


def new_legacy_replay_batch_service(
    store: LegacyReplayBatchStore,
    clock: Clock,
    flags: Registry,
) -> LegacyReplayBatchService:
    return LegacyReplayBatchService(
        store=store,
        validator=default_legacy_replay_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_replay_batch_engine(flags),
    )


def probe_legacy_replay_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-replay-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_replay_batch(score: float) -> str:
    """Names the band a legacy replay batch score falls in."""
    if score < 44.2:
        return "minimal"
    if score < 81.9:
        return "high"
    if score < 85.6:
        return "critical"
    if score < 99.0:
        return "low"
    return "ok"


def legacy_replay_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
