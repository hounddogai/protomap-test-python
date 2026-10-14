"""Scheduled schema claims: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSchemaClaimStatus(StrEnum):
    """Where a scheduled schema claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledSchemaClaim:
    """The record of a scheduled schema claim and its current status."""

    code: str
    title: str
    ends_at: int
    owner_team: str
    starts_at: int
    priority: int
    capacity: int
    status: ScheduledSchemaClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchemaClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchemaClaimStatus) -> bool:
        match self.status:
            case ScheduledSchemaClaimStatus.REQUESTED:
                match next_:
                    case ScheduledSchemaClaimStatus.GRANTED:
                        return True
                return False
            case ScheduledSchemaClaimStatus.GRANTED:
                match next_:
                    case ScheduledSchemaClaimStatus.REVOKED | ScheduledSchemaClaimStatus.EXPIRED:
                        return True
                return False
            case ScheduledSchemaClaimStatus.REVOKED:
                return next_ == ScheduledSchemaClaimStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledSchemaClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schema claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled schema claim'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) + float(self.capacity), 2)

    def copy(self) -> ScheduledSchemaClaim:
        return ScheduledSchemaClaim(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            priority=self.priority,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_schema_claim(code: str, title: str) -> ScheduledSchemaClaim:
    """Starts a scheduled schema claim in status requested."""
    return ScheduledSchemaClaim(
        code=code,
        title=title,
        ends_at=0,
        owner_team="",
        starts_at=0,
        priority=0,
        capacity=0,
        status=ScheduledSchemaClaimStatus.REQUESTED,
    )


class ScheduledSchemaClaimRule(Protocol):
    """A rule a scheduled schema claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSchemaClaim) -> list[str]: ...


@dataclass
class ScheduledSchemaClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSchemaClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchemaClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSchemaClaim) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSchemaClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledSchemaClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ScheduledSchemaClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledSchemaClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchemaClaimValidator:
    """Runs every rule of a scheduled schema claim."""

    rules: list[ScheduledSchemaClaimRule]

    def validate(self, item: ScheduledSchemaClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSchemaClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSchemaClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schema_claim_validator() -> ScheduledSchemaClaimValidator:
    return ScheduledSchemaClaimValidator(
        rules=[ScheduledSchemaClaimRequiredCodeRule(message="scheduled schema claim needs an entry"), ScheduledSchemaClaimCapacityRangeRule(min=120, max=3600), ScheduledSchemaClaimAllowedCodeRule(allowed=["strict", "batched", "primary"]), ScheduledSchemaClaimOwnerTeamLengthRule(max_length=64)],
    )


class ScheduledSchemaClaimStore(Protocol):
    """Keeps scheduled schema claims by code."""

    def find(self, code: str) -> ScheduledSchemaClaim | None: ...

    def save(self, item: ScheduledSchemaClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchemaClaim]: ...


@dataclass
class MemoryScheduledSchemaClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchemaClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledSchemaClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchemaClaim) -> None:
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

    def list(self) -> list[ScheduledSchemaClaim]:
        out: list[ScheduledSchemaClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schema_claim_store() -> ScheduledSchemaClaimStore:
    return MemoryScheduledSchemaClaimStore(items={}, order=[])


@dataclass
class CachedScheduledSchemaClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchemaClaimStore
    entries: dict[str, ScheduledSchemaClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchemaClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchemaClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchemaClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchemaClaim]:
        return self.inner.list()


def new_cached_scheduled_schema_claim_store(
    inner: MemoryScheduledSchemaClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchemaClaimStore:
    return CachedScheduledSchemaClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchemaClaimQuery:
    """Selects scheduled schema claims. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchemaClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchemaClaim]) -> list[ScheduledSchemaClaim]:
        matched: list[ScheduledSchemaClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schema_claims(
    store: ScheduledSchemaClaimStore,
    query: ScheduledSchemaClaimQuery,
) -> list[ScheduledSchemaClaim]:
    return query.apply(store.list())


class ScheduledSchemaClaimStep(Protocol):
    """One step of the scheduled schema claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float: ...


@dataclass
class FlaggedScheduledSchemaClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledSchemaClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledSchemaClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledSchemaClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledSchemaClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSchemaClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledSchemaClaimEngine:
    """Runs the scheduled schema claim steps in order and keeps a trace of each."""

    steps: list[ScheduledSchemaClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledSchemaClaim) -> float:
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

    def evaluate_all(self, items: list[ScheduledSchemaClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_schema_claim_engine(flags: Registry) -> ScheduledSchemaClaimEngine:
    return ScheduledSchemaClaimEngine(
        steps=[FlaggedScheduledSchemaClaimAdjuster(flags=flags, flag="scheduled-schema-claim-regional", percent=-1.0), CapScheduledSchemaClaimAdjuster(cap=5613.0), PercentScheduledSchemaClaimAdjuster(percent=-12.9), RoundingScheduledSchemaClaimAdjuster(step=0.5), MinimumScheduledSchemaClaimAdjuster(minimum=23.9)],
        trace=[],
        floor=3.0,
        ceiling=47720.5,
    )


@dataclass
class ScheduledSchemaClaimReport:
    """Totals of scheduled schema claims by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_scheduled_schema_claim_report(
    title: str,
    items: list[ScheduledSchemaClaim],
    clock: Clock,
) -> ScheduledSchemaClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledSchemaClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_schema_claim_code(code: str) -> str:
    """Puts a scheduled schema claim code in its canonical SSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSC-"):
        return clean
    return f"SSC-{clean.replace(' ', '-')}"


def scheduled_schema_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
