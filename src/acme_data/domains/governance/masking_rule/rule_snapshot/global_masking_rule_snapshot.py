"""Global masking rule snapshots: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class GlobalMaskingRuleSnapshotStatus(StrEnum):
    """Where a global masking rule snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalMaskingRuleSnapshot:
    """One global masking rule snapshot, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    null_ratio: float
    amount: float
    status: GlobalMaskingRuleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMaskingRuleSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalMaskingRuleSnapshotStatus) -> bool:
        match self.status:
            case GlobalMaskingRuleSnapshotStatus.DRAFT:
                return next_ == GlobalMaskingRuleSnapshotStatus.PENDING or next_ == GlobalMaskingRuleSnapshotStatus.ACTIVE
            case GlobalMaskingRuleSnapshotStatus.PENDING:
                return next_ == GlobalMaskingRuleSnapshotStatus.ACTIVE or next_ == GlobalMaskingRuleSnapshotStatus.CLOSED
            case GlobalMaskingRuleSnapshotStatus.ACTIVE:
                match next_:
                    case GlobalMaskingRuleSnapshotStatus.SUSPENDED | GlobalMaskingRuleSnapshotStatus.CLOSED:
                        return True
                return False
            case GlobalMaskingRuleSnapshotStatus.SUSPENDED:
                return next_ == GlobalMaskingRuleSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: GlobalMaskingRuleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global masking rule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.null_ratio + self.amount, 2)

    def copy(self) -> GlobalMaskingRuleSnapshot:
        return GlobalMaskingRuleSnapshot(
            code=self.code,
            name=self.name,
            channel=self.channel,
            null_ratio=self.null_ratio,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_masking_rule_snapshot(code: str, name: str) -> GlobalMaskingRuleSnapshot:
    """Starts a global masking rule snapshot in status draft."""
    return GlobalMaskingRuleSnapshot(
        code=code,
        name=name,
        channel="",
        null_ratio=0.0,
        amount=0.0,
        status=GlobalMaskingRuleSnapshotStatus.DRAFT,
    )


class GlobalMaskingRuleSnapshotRule(Protocol):
    """A rule a global masking rule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]: ...


@dataclass
class GlobalMaskingRuleSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalMaskingRuleSnapshotNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMaskingRuleSnapshotNameLengthRule:
    max_length: int

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMaskingRuleSnapshotAllowedChannelRule:
    allowed: list[str]

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is stale"]
        return []


@dataclass
class GlobalMaskingRuleSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMaskingRuleSnapshotValidator:
    """Runs every rule of a global masking rule snapshot."""

    rules: list[GlobalMaskingRuleSnapshotRule]

    def validate(self, item: GlobalMaskingRuleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMaskingRuleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMaskingRuleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_masking_rule_snapshot_validator() -> GlobalMaskingRuleSnapshotValidator:
    return GlobalMaskingRuleSnapshotValidator(
        rules=[GlobalMaskingRuleSnapshotCodePrefixRule(prefix="OPS"), GlobalMaskingRuleSnapshotNullRatioRangeRule(min=1.2, max=3399.0), GlobalMaskingRuleSnapshotNameLengthRule(max_length=255), GlobalMaskingRuleSnapshotAllowedChannelRule(allowed=["rolling", "manual", "strict"]), GlobalMaskingRuleSnapshotCodeLengthRule(max_length=3600)],
    )


class GlobalMaskingRuleSnapshotStore(Protocol):
    """Keeps global masking rule snapshots by code."""

    def find(self, code: str) -> GlobalMaskingRuleSnapshot | None: ...

    def save(self, item: GlobalMaskingRuleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMaskingRuleSnapshot]: ...


@dataclass
class MemoryGlobalMaskingRuleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMaskingRuleSnapshot]
    order: list[str]

    def find(self, code: str) -> GlobalMaskingRuleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMaskingRuleSnapshot) -> None:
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

    def list(self) -> list[GlobalMaskingRuleSnapshot]:
        out: list[GlobalMaskingRuleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_masking_rule_snapshot_store() -> GlobalMaskingRuleSnapshotStore:
    return MemoryGlobalMaskingRuleSnapshotStore(items={}, order=[])


@dataclass
class CachedGlobalMaskingRuleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMaskingRuleSnapshotStore
    entries: dict[str, GlobalMaskingRuleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMaskingRuleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMaskingRuleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMaskingRuleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMaskingRuleSnapshot]:
        return self.inner.list()


def new_cached_global_masking_rule_snapshot_store(
    inner: MemoryGlobalMaskingRuleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> GlobalMaskingRuleSnapshotStore:
    return CachedGlobalMaskingRuleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMaskingRuleSnapshotQuery:
    """Selects global masking rule snapshots. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMaskingRuleSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMaskingRuleSnapshot]) -> list[GlobalMaskingRuleSnapshot]:
        matched: list[GlobalMaskingRuleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_masking_rule_snapshots(
    store: GlobalMaskingRuleSnapshotStore,
    query: GlobalMaskingRuleSnapshotQuery,
) -> list[GlobalMaskingRuleSnapshot]:
    return query.apply(store.list())


class GlobalMaskingRuleSnapshotStep(Protocol):
    """One step of the global masking rule snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMaskingRuleSnapshot, value: float) -> float: ...


@dataclass
class ChannelGlobalMaskingRuleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalMaskingRuleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalMaskingRuleSnapshotNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: GlobalMaskingRuleSnapshot, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumGlobalMaskingRuleSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalMaskingRuleSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalMaskingRuleSnapshotEngine:
    """Runs the global masking rule snapshot steps in order and keeps a trace of each."""

    steps: list[GlobalMaskingRuleSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalMaskingRuleSnapshot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[GlobalMaskingRuleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_masking_rule_snapshot_engine() -> GlobalMaskingRuleSnapshotEngine:
    return GlobalMaskingRuleSnapshotEngine(
        steps=[ChannelGlobalMaskingRuleSnapshotAdjuster(factors={"central": 1.2}), GlobalMaskingRuleSnapshotNullRatioOffsetAdjuster(weight=1.08), MinimumGlobalMaskingRuleSnapshotAdjuster(minimum=32.3)],
        trace=[],
        floor=2.6,
        ceiling=49806.1,
    )


def global_masking_rule_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49677.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49677.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_masking_rule_snapshot_code(code: str) -> str:
    """Puts a global masking rule snapshot code in its canonical GMRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GMRS-"):
        return clean
    return f"GMRS-{clean.replace(' ', '-')}"
