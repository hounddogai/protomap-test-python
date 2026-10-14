"""Tiered replay ledgers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredReplayLedgerStatus(StrEnum):
    """Where a tiered replay ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredReplayLedger:
    """A tiered replay ledger as the replay team keeps it."""

    code: str
    title: str
    dataset_id: str
    row_count: int
    ceiling: float
    status: TieredReplayLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredReplayLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredReplayLedgerStatus) -> bool:
        match self.status:
            case TieredReplayLedgerStatus.DRAFT:
                match next_:
                    case TieredReplayLedgerStatus.PENDING:
                        return True
                return False
            case TieredReplayLedgerStatus.PENDING:
                match next_:
                    case TieredReplayLedgerStatus.ACTIVE | TieredReplayLedgerStatus.CLOSED:
                        return True
                return False
            case TieredReplayLedgerStatus.ACTIVE:
                match next_:
                    case TieredReplayLedgerStatus.SUSPENDED | TieredReplayLedgerStatus.CLOSED:
                        return True
                return False
            case TieredReplayLedgerStatus.SUSPENDED:
                return next_ == TieredReplayLedgerStatus.CLOSED
        return False

    def move_to(self, next_: TieredReplayLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered replay ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered replay ledger'} {self.code}"

    def net_value(self) -> float:
        return round(self.ceiling - float(self.row_count), 2)

    def copy(self) -> TieredReplayLedger:
        return TieredReplayLedger(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_replay_ledger(code: str, title: str) -> TieredReplayLedger:
    """Starts a tiered replay ledger in status draft."""
    return TieredReplayLedger(
        code=code,
        title=title,
        dataset_id="",
        row_count=0,
        ceiling=0.0,
        status=TieredReplayLedgerStatus.DRAFT,
    )


class TieredReplayLedgerRule(Protocol):
    """A rule a tiered replay ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredReplayLedger) -> list[str]: ...


@dataclass
class TieredReplayLedgerDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredReplayLedger) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayLedgerCeilingRangeRule:
    min: float
    max: float

    def check(self, item: TieredReplayLedger) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class TieredReplayLedgerTitleLengthRule:
    max_length: int

    def check(self, item: TieredReplayLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayLedgerValidator:
    """Runs every rule of a tiered replay ledger."""

    rules: list[TieredReplayLedgerRule]

    def validate(self, item: TieredReplayLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredReplayLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredReplayLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_replay_ledger_validator() -> TieredReplayLedgerValidator:
    return TieredReplayLedgerValidator(
        rules=[TieredReplayLedgerDatasetIdLengthRule(max_length=255), TieredReplayLedgerCeilingRangeRule(min=5.2, max=4929.1), TieredReplayLedgerTitleLengthRule(max_length=80)],
    )


class TieredReplayLedgerStore(Protocol):
    """Keeps tiered replay ledgers by code."""

    def find(self, code: str) -> TieredReplayLedger | None: ...

    def save(self, item: TieredReplayLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredReplayLedger]: ...


@dataclass
class MemoryTieredReplayLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredReplayLedger]
    order: list[str]

    def find(self, code: str) -> TieredReplayLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredReplayLedger) -> None:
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

    def list(self) -> list[TieredReplayLedger]:
        out: list[TieredReplayLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_replay_ledger_store() -> TieredReplayLedgerStore:
    return MemoryTieredReplayLedgerStore(items={}, order=[])


@dataclass
class CachedTieredReplayLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredReplayLedgerStore
    entries: dict[str, TieredReplayLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredReplayLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredReplayLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredReplayLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredReplayLedger]:
        return self.inner.list()


def new_cached_tiered_replay_ledger_store(
    inner: MemoryTieredReplayLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredReplayLedgerStore:
    return CachedTieredReplayLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredReplayLedgerQuery:
    """Selects tiered replay ledgers. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredReplayLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredReplayLedger]) -> list[TieredReplayLedger]:
        matched: list[TieredReplayLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_replay_ledgers(
    store: TieredReplayLedgerStore,
    query: TieredReplayLedgerQuery,
) -> list[TieredReplayLedger]:
    return query.apply(store.list())


class TieredReplayLedgerAdjuster(Protocol):
    """One step of the tiered replay ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredReplayLedger, value: float) -> float: ...


@dataclass
class FlaggedTieredReplayLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredReplayLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleTieredReplayLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredReplayLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredReplayLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredReplayLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredReplayLedgerRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: TieredReplayLedger, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredReplayLedgerEngine:
    """Runs the tiered replay ledger steps in order and keeps a trace of each."""

    steps: list[TieredReplayLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredReplayLedger) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredReplayLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_replay_ledger_engine(flags: Registry) -> TieredReplayLedgerEngine:
    return TieredReplayLedgerEngine(
        steps=[FlaggedTieredReplayLedgerAdjuster(flags=flags, flag="tiered-replay-ledger-strict", percent=-8.8), TitleTieredReplayLedgerAdjuster(factors={"central": 1.18}), PercentTieredReplayLedgerAdjuster(percent=-18.2), TieredReplayLedgerRowCountOffsetAdjuster(weight=0.92)],
        trace=[],
        floor=0.3,
        ceiling=28245.2,
    )


def probe_tiered_replay_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-replay-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_replay_ledger_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_tiered_replay_ledger_code(code: str) -> str:
    """Puts a tiered replay ledger code in its canonical TRL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRL-"):
        return clean
    return f"TRL-{clean.replace(' ', '-')}"


def tiered_replay_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34031.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34031.0:
            break
        spent += amount
        accepted += 1
    return accepted
