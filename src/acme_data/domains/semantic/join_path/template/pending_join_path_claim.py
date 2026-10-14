"""Pending join path claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingJoinPathClaimStatus(StrEnum):
    """Where a pending join path claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingJoinPathClaim:
    """The record of a pending join path claim and its current status."""

    code: str
    name: str
    null_ratio: float
    column: str
    category: str
    status: PendingJoinPathClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingJoinPathClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingJoinPathClaimStatus) -> bool:
        match self.status:
            case PendingJoinPathClaimStatus.DRAFT:
                match next_:
                    case PendingJoinPathClaimStatus.SUSPENDED | PendingJoinPathClaimStatus.CLOSED:
                        return True
                return False
            case PendingJoinPathClaimStatus.PENDING:
                match next_:
                    case PendingJoinPathClaimStatus.SUSPENDED:
                        return True
                return False
            case PendingJoinPathClaimStatus.ACTIVE:
                match next_:
                    case PendingJoinPathClaimStatus.CLOSED:
                        return True
                return False
            case PendingJoinPathClaimStatus.SUSPENDED:
                return next_ == PendingJoinPathClaimStatus.CLOSED
        return False

    def move_to(self, next_: PendingJoinPathClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending join path claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> PendingJoinPathClaim:
        return PendingJoinPathClaim(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            column=self.column,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_join_path_claim(code: str, name: str) -> PendingJoinPathClaim:
    """Starts a pending join path claim in status draft."""
    return PendingJoinPathClaim(
        code=code,
        name=name,
        null_ratio=0.0,
        column="",
        category="",
        status=PendingJoinPathClaimStatus.DRAFT,
    )


class PendingJoinPathClaimRule(Protocol):
    """A rule a pending join path claim must pass. Check returns its problems, or none."""

    def check(self, item: PendingJoinPathClaim) -> list[str]: ...


@dataclass
class PendingJoinPathClaimRequiredNameRule:
    message: str

    def check(self, item: PendingJoinPathClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingJoinPathClaimNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingJoinPathClaim) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class PendingJoinPathClaimCodeLengthRule:
    max_length: int

    def check(self, item: PendingJoinPathClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingJoinPathClaimNameLengthRule:
    max_length: int

    def check(self, item: PendingJoinPathClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingJoinPathClaimValidator:
    """Runs every rule of a pending join path claim."""

    rules: list[PendingJoinPathClaimRule]

    def validate(self, item: PendingJoinPathClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingJoinPathClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingJoinPathClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_join_path_claim_validator() -> PendingJoinPathClaimValidator:
    return PendingJoinPathClaimValidator(
        rules=[PendingJoinPathClaimRequiredNameRule(message="pending join path claim needs an entry"), PendingJoinPathClaimNullRatioRangeRule(min=3.3, max=1812.8), PendingJoinPathClaimCodeLengthRule(max_length=64), PendingJoinPathClaimNameLengthRule(max_length=3600)],
    )


class PendingJoinPathClaimStore(Protocol):
    """Keeps pending join path claims by code."""

    def find(self, code: str) -> PendingJoinPathClaim | None: ...

    def save(self, item: PendingJoinPathClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingJoinPathClaim]: ...


@dataclass
class MemoryPendingJoinPathClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingJoinPathClaim]
    order: list[str]

    def find(self, code: str) -> PendingJoinPathClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingJoinPathClaim) -> None:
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

    def list(self) -> list[PendingJoinPathClaim]:
        out: list[PendingJoinPathClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_join_path_claim_store() -> PendingJoinPathClaimStore:
    return MemoryPendingJoinPathClaimStore(items={}, order=[])


@dataclass
class CachedPendingJoinPathClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingJoinPathClaimStore
    entries: dict[str, PendingJoinPathClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingJoinPathClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingJoinPathClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingJoinPathClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingJoinPathClaim]:
        return self.inner.list()


def new_cached_pending_join_path_claim_store(
    inner: MemoryPendingJoinPathClaimStore,
    ttl: int,
    clock: Clock,
) -> PendingJoinPathClaimStore:
    return CachedPendingJoinPathClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingJoinPathClaimQuery:
    """Selects pending join path claims. Empty fields match all."""

    category: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingJoinPathClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingJoinPathClaim]) -> list[PendingJoinPathClaim]:
        matched: list[PendingJoinPathClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_join_path_claims(
    store: PendingJoinPathClaimStore,
    query: PendingJoinPathClaimQuery,
) -> list[PendingJoinPathClaim]:
    return query.apply(store.list())


class PendingJoinPathClaimFactor(Protocol):
    """One step of the pending join path claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingJoinPathClaim, value: float) -> float: ...


@dataclass
class TieredPendingJoinPathClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingJoinPathClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingJoinPathClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingJoinPathClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingJoinPathClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingJoinPathClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingJoinPathClaimNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: PendingJoinPathClaim, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PendingJoinPathClaimEngine:
    """Runs the pending join path claim steps in order and keeps a trace of each."""

    steps: list[PendingJoinPathClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingJoinPathClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingJoinPathClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_join_path_claim_engine() -> PendingJoinPathClaimEngine:
    return PendingJoinPathClaimEngine(
        steps=[TieredPendingJoinPathClaimAdjuster(bounds=[2010.0, 3415.0, 6467.0, 7773.0], rates=[1.04, 0.9, 1.17, 1.04]), RoundingPendingJoinPathClaimAdjuster(step=0.05), PercentPendingJoinPathClaimAdjuster(percent=18.3), PendingJoinPathClaimNullRatioOffsetAdjuster(weight=0.05)],
        trace=[],
        floor=2.6,
        ceiling=79599.5,
    )


@dataclass
class PendingJoinPathClaimReport:
    """Totals of pending join path claims by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_join_path_claim_report(
    title: str,
    items: list[PendingJoinPathClaim],
    clock: Clock,
) -> PendingJoinPathClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingJoinPathClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingJoinPathClaimService:
    """Moves pending join path claims through their life cycle and keeps a journal of what it did."""

    store: PendingJoinPathClaimStore
    validator: PendingJoinPathClaimValidator
    clock: Clock
    journal: list[str]
    engine: PendingJoinPathClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending join path claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingJoinPathClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending join path claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingJoinPathClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending join path claim {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_join_path_claim_service(
    store: PendingJoinPathClaimStore,
    clock: Clock,
) -> PendingJoinPathClaimService:
    return PendingJoinPathClaimService(
        store=store,
        validator=default_pending_join_path_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_join_path_claim_engine(),
    )


def probe_pending_join_path_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-join-path-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_join_path_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_join_path_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
