"""Join path checkpoints: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathCheckpointStatus(StrEnum):
    """Where a join path checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class JoinPathCheckpoint:
    """A join path checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    revision: int
    approved: bool
    rate: float
    amount: float
    starts_at: int
    status: JoinPathCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: JoinPathCheckpointStatus) -> bool:
        match self.status:
            case JoinPathCheckpointStatus.OPEN:
                match next_:
                    case JoinPathCheckpointStatus.RESOLVED:
                        return True
                return False
            case JoinPathCheckpointStatus.IN_REVIEW:
                match next_:
                    case JoinPathCheckpointStatus.ARCHIVED:
                        return True
                return False
            case JoinPathCheckpointStatus.RESOLVED:
                match next_:
                    case JoinPathCheckpointStatus.REOPENED:
                        return True
                return False
            case JoinPathCheckpointStatus.REOPENED:
                return next_ == JoinPathCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: JoinPathCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.starts_at) - self.rate, 2)

    def copy(self) -> JoinPathCheckpoint:
        return JoinPathCheckpoint(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            revision=self.revision,
            approved=self.approved,
            rate=self.rate,
            amount=self.amount,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_checkpoint(code: str, label: str) -> JoinPathCheckpoint:
    """Starts a join path checkpoint in status open."""
    return JoinPathCheckpoint(
        code=code,
        label=label,
        checksum="",
        revision=0,
        approved=False,
        rate=0.0,
        amount=0.0,
        starts_at=0,
        status=JoinPathCheckpointStatus.OPEN,
    )


class JoinPathCheckpointRule(Protocol):
    """A rule a join path checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathCheckpoint) -> list[str]: ...


@dataclass
class JoinPathCheckpointApprovedGuardRule:
    limit: int

    def check(self, item: JoinPathCheckpoint) -> list[str]:
        if item.approved and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while approved"]
        return []


@dataclass
class JoinPathCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathCheckpoint) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class JoinPathCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathCheckpoint) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathCheckpointValidator:
    """Runs every rule of a join path checkpoint."""

    rules: list[JoinPathCheckpointRule]

    def validate(self, item: JoinPathCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_checkpoint_validator() -> JoinPathCheckpointValidator:
    return JoinPathCheckpointValidator(
        rules=[JoinPathCheckpointApprovedGuardRule(limit=64), JoinPathCheckpointAmountRangeRule(min=7.5, max=1517.2), JoinPathCheckpointRevisionRangeRule(min=16, max=255), JoinPathCheckpointCodePrefixRule(prefix="OPS")],
    )


class JoinPathCheckpointStore(Protocol):
    """Keeps join path checkpoints by code."""

    def find(self, code: str) -> JoinPathCheckpoint | None: ...

    def save(self, item: JoinPathCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathCheckpoint]: ...


@dataclass
class MemoryJoinPathCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathCheckpoint]
    order: list[str]

    def find(self, code: str) -> JoinPathCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathCheckpoint) -> None:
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

    def list(self) -> list[JoinPathCheckpoint]:
        out: list[JoinPathCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_checkpoint_store() -> JoinPathCheckpointStore:
    return MemoryJoinPathCheckpointStore(items={}, order=[])


@dataclass
class CachedJoinPathCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathCheckpointStore
    entries: dict[str, JoinPathCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathCheckpoint]:
        return self.inner.list()


def new_cached_join_path_checkpoint_store(
    inner: MemoryJoinPathCheckpointStore,
    ttl: int,
    clock: Clock,
) -> JoinPathCheckpointStore:
    return CachedJoinPathCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class JoinPathCheckpointQuery:
    """Selects join path checkpoints. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathCheckpoint]) -> list[JoinPathCheckpoint]:
        matched: list[JoinPathCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_checkpoints(
    store: JoinPathCheckpointStore,
    query: JoinPathCheckpointQuery,
) -> list[JoinPathCheckpoint]:
    return query.apply(store.list())


class JoinPathCheckpointModifier(Protocol):
    """One step of the join path checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float: ...


@dataclass
class CapJoinPathCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelJoinPathCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentJoinPathCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumJoinPathCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathCheckpointRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RoundingJoinPathCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathCheckpointEngine:
    """Runs the join path checkpoint steps in order and keeps a trace of each."""

    steps: list[JoinPathCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathCheckpoint) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_checkpoint_engine() -> JoinPathCheckpointEngine:
    return JoinPathCheckpointEngine(
        steps=[CapJoinPathCheckpointAdjuster(cap=18705.0), LabelJoinPathCheckpointAdjuster(factors={"central": 0.81, "retail": 0.92}), PercentJoinPathCheckpointAdjuster(percent=16.8), MinimumJoinPathCheckpointAdjuster(minimum=16.5), JoinPathCheckpointRateOffsetAdjuster(weight=0.99), RoundingJoinPathCheckpointAdjuster(step=0.1)],
        trace=[],
        floor=4.7,
        ceiling=38313.7,
    )


@dataclass
class JoinPathCheckpointReport:
    """Totals of join path checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_join_path_checkpoint_report(
    title: str,
    items: list[JoinPathCheckpoint],
    clock: Clock,
) -> JoinPathCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathCheckpointManager:
    """Moves join path checkpoints through their life cycle and keeps a journal of what it did."""

    store: JoinPathCheckpointStore
    validator: JoinPathCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_join_path_checkpoint_manager(store: JoinPathCheckpointStore, clock: Clock) -> JoinPathCheckpointManager:
    return JoinPathCheckpointManager(
        store=store,
        validator=default_join_path_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_checkpoint_engine(),
    )


def normalize_join_path_checkpoint_code(code: str) -> str:
    """Puts a join path checkpoint code in its canonical JPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPC-"):
        return clean
    return f"JPC-{clean.replace(' ', '-')}"


def join_path_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_join_path_checkpoint(score: float) -> str:
    """Names the band a join path checkpoint score falls in."""
    if score < 43.5:
        return "critical"
    if score < 89.4:
        return "low"
    return "medium"


def probe_join_path_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
