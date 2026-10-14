"""Capped replay batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedReplayBatchStatus(StrEnum):
    """Where a capped replay batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedReplayBatch:
    """A capped replay batch. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    batch_size: int
    dataset_id: str
    locale: str
    status: CappedReplayBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayBatchStatus) -> bool:
        match self.status:
            case CappedReplayBatchStatus.DRAFT:
                return next_ == CappedReplayBatchStatus.PENDING
            case CappedReplayBatchStatus.PENDING:
                match next_:
                    case CappedReplayBatchStatus.CLOSED:
                        return True
                return False
            case CappedReplayBatchStatus.ACTIVE:
                return next_ == CappedReplayBatchStatus.SUSPENDED
            case CappedReplayBatchStatus.SUSPENDED:
                match next_:
                    case CappedReplayBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedReplayBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.version) + float(self.batch_size), 2)

    def copy(self) -> CappedReplayBatch:
        return CappedReplayBatch(
            code=self.code,
            name=self.name,
            version=self.version,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_replay_batch(code: str, name: str) -> CappedReplayBatch:
    """Starts a capped replay batch in status draft."""
    return CappedReplayBatch(
        code=code,
        name=name,
        version=0,
        batch_size=0,
        dataset_id="",
        locale="",
        status=CappedReplayBatchStatus.DRAFT,
    )


class CappedReplayBatchRule(Protocol):
    """A rule a capped replay batch must pass. Check returns its problems, or none."""

    def check(self, item: CappedReplayBatch) -> list[str]: ...


@dataclass
class CappedReplayBatchLocaleLengthRule:
    max_length: int

    def check(self, item: CappedReplayBatch) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayBatchNameLengthRule:
    max_length: int

    def check(self, item: CappedReplayBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayBatchCodePrefixRule:
    prefix: str

    def check(self, item: CappedReplayBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedReplayBatchCodeLengthRule:
    max_length: int

    def check(self, item: CappedReplayBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayBatchValidator:
    """Runs every rule of a capped replay batch."""

    rules: list[CappedReplayBatchRule]

    def validate(self, item: CappedReplayBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedReplayBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedReplayBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_replay_batch_validator() -> CappedReplayBatchValidator:
    return CappedReplayBatchValidator(
        rules=[CappedReplayBatchLocaleLengthRule(max_length=32), CappedReplayBatchNameLengthRule(max_length=16), CappedReplayBatchCodePrefixRule(prefix="ACM"), CappedReplayBatchCodeLengthRule(max_length=3600)],
    )


class CappedReplayBatchStore(Protocol):
    """Keeps capped replay batches by code."""

    def find(self, code: str) -> CappedReplayBatch | None: ...

    def save(self, item: CappedReplayBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedReplayBatch]: ...


@dataclass
class MemoryCappedReplayBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedReplayBatch]
    order: list[str]

    def find(self, code: str) -> CappedReplayBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedReplayBatch) -> None:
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

    def list(self) -> list[CappedReplayBatch]:
        out: list[CappedReplayBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_replay_batch_store() -> CappedReplayBatchStore:
    return MemoryCappedReplayBatchStore(items={}, order=[])


@dataclass
class CachedCappedReplayBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedReplayBatchStore
    entries: dict[str, CappedReplayBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedReplayBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedReplayBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedReplayBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedReplayBatch]:
        return self.inner.list()


def new_cached_capped_replay_batch_store(
    inner: MemoryCappedReplayBatchStore,
    ttl: int,
    clock: Clock,
) -> CappedReplayBatchStore:
    return CachedCappedReplayBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedReplayBatchQuery:
    """Selects capped replay batches. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedReplayBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedReplayBatch]) -> list[CappedReplayBatch]:
        matched: list[CappedReplayBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_replay_batches(
    store: CappedReplayBatchStore,
    query: CappedReplayBatchQuery,
) -> list[CappedReplayBatch]:
    return query.apply(store.list())


class CappedReplayBatchFactor(Protocol):
    """One step of the capped replay batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedReplayBatch, value: float) -> float: ...


@dataclass
class MinimumCappedReplayBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedReplayBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedReplayBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedReplayBatchVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedCappedReplayBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleCappedReplayBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedReplayBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedReplayBatchEngine:
    """Runs the capped replay batch steps in order and keeps a trace of each."""

    steps: list[CappedReplayBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedReplayBatch) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedReplayBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_replay_batch_engine(flags: Registry) -> CappedReplayBatchEngine:
    return CappedReplayBatchEngine(
        steps=[MinimumCappedReplayBatchAdjuster(minimum=34.1), TieredCappedReplayBatchAdjuster(bounds=[2960.0, 6903.0, 9152.0], rates=[1.2, 1.16, 1.06]), RoundingCappedReplayBatchAdjuster(step=5.0), CappedReplayBatchVersionOffsetAdjuster(weight=0.74), FlaggedCappedReplayBatchAdjuster(flags=flags, flag="capped-replay-batch-manual", percent=-5.0), LocaleCappedReplayBatchAdjuster(factors={"online": 1.16})],
        trace=[],
        floor=0.2,
        ceiling=96764.5,
    )


@dataclass
class CappedReplayBatchView:
    """How screens and exports show a capped replay batch."""

    code_text: str
    name: str
    version: str
    batch_size: str
    dataset_id_text: str
    locale: str
    status_label: str


def to_capped_replay_batch_view(item: CappedReplayBatch) -> CappedReplayBatchView:
    return CappedReplayBatchView(
        code_text=truncate(item.code, 40),
        name=item.name,
        version=str(item.version),
        batch_size=str(item.batch_size),
        dataset_id_text=item.dataset_id,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_capped_replay_batch_views(items: list[CappedReplayBatch]) -> list[CappedReplayBatchView]:
    views: list[CappedReplayBatchView] = []
    for item in items:
        views.append(to_capped_replay_batch_view(item))
    return views


def sum_capped_replay_batch_view(view: CappedReplayBatchView) -> float:
    parsed_version = int(view.version)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_version) + float(parsed_batch_size)


@dataclass
class CappedReplayBatchService:
    """Moves capped replay batches through their life cycle and keeps a journal of what it did."""

    store: CappedReplayBatchStore
    validator: CappedReplayBatchValidator
    clock: Clock
    journal: list[str]
    engine: CappedReplayBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped replay batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedReplayBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped replay batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedReplayBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped replay batch {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_replay_batch_service(
    store: CappedReplayBatchStore,
    clock: Clock,
    flags: Registry,
) -> CappedReplayBatchService:
    return CappedReplayBatchService(
        store=store,
        validator=default_capped_replay_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_replay_batch_engine(flags),
    )


def capped_replay_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_capped_replay_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-replay-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_replay_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
