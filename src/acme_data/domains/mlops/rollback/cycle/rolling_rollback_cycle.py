"""Rolling rollback cycles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingRollbackCycleStatus(StrEnum):
    """Where a rolling rollback cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingRollbackCycle:
    """A rolling rollback cycle. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    bytes_scanned: int
    summary: str
    quantity: int
    tags: list[str]
    window_days: int
    status: RollingRollbackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRollbackCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingRollbackCycleStatus) -> bool:
        match self.status:
            case RollingRollbackCycleStatus.REQUESTED:
                match next_:
                    case RollingRollbackCycleStatus.EXPIRED:
                        return True
                return False
            case RollingRollbackCycleStatus.GRANTED:
                return next_ == RollingRollbackCycleStatus.REVOKED
            case RollingRollbackCycleStatus.REVOKED:
                return next_ == RollingRollbackCycleStatus.EXPIRED
        return False

    def move_to(self, next_: RollingRollbackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling rollback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.quantity) - float(self.updated_at), 2)

    def copy(self) -> RollingRollbackCycle:
        return RollingRollbackCycle(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            summary=self.summary,
            quantity=self.quantity,
            tags=self.tags,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_rollback_cycle(code: str, label: str) -> RollingRollbackCycle:
    """Starts a rolling rollback cycle in status requested."""
    return RollingRollbackCycle(
        code=code,
        label=label,
        updated_at=0,
        bytes_scanned=0,
        summary="",
        quantity=0,
        tags=[],
        window_days=0,
        status=RollingRollbackCycleStatus.REQUESTED,
    )


class RollingRollbackCycleRule(Protocol):
    """A rule a rolling rollback cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingRollbackCycle) -> list[str]: ...


@dataclass
class RollingRollbackCycleRequiredLabelRule:
    message: str

    def check(self, item: RollingRollbackCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRollbackCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingRollbackCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RollingRollbackCycleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingRollbackCycle) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RollingRollbackCycleSummaryLengthRule:
    max_length: int

    def check(self, item: RollingRollbackCycle) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingRollbackCycleCodePrefixRule:
    prefix: str

    def check(self, item: RollingRollbackCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingRollbackCycleRequiredSummaryRule:
    message: str

    def check(self, item: RollingRollbackCycle) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRollbackCycleValidator:
    """Runs every rule of a rolling rollback cycle."""

    rules: list[RollingRollbackCycleRule]

    def validate(self, item: RollingRollbackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingRollbackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRollbackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_rollback_cycle_validator() -> RollingRollbackCycleValidator:
    return RollingRollbackCycleValidator(
        rules=[RollingRollbackCycleRequiredLabelRule(message="rolling rollback cycle needs a value"), RollingRollbackCycleAllowedCodeRule(allowed=[]), RollingRollbackCycleWindowDaysRangeRule(min=16, max=80), RollingRollbackCycleSummaryLengthRule(max_length=80), RollingRollbackCycleCodePrefixRule(prefix="OPS"), RollingRollbackCycleRequiredSummaryRule(message="rolling rollback cycle needs an entry")],
    )


class RollingRollbackCycleStore(Protocol):
    """Keeps rolling rollback cycles by code."""

    def find(self, code: str) -> RollingRollbackCycle | None: ...

    def save(self, item: RollingRollbackCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRollbackCycle]: ...


@dataclass
class MemoryRollingRollbackCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRollbackCycle]
    order: list[str]

    def find(self, code: str) -> RollingRollbackCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRollbackCycle) -> None:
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

    def list(self) -> list[RollingRollbackCycle]:
        out: list[RollingRollbackCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_rollback_cycle_store() -> RollingRollbackCycleStore:
    return MemoryRollingRollbackCycleStore(items={}, order=[])


@dataclass
class CachedRollingRollbackCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRollbackCycleStore
    entries: dict[str, RollingRollbackCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRollbackCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRollbackCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRollbackCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRollbackCycle]:
        return self.inner.list()


def new_cached_rolling_rollback_cycle_store(
    inner: MemoryRollingRollbackCycleStore,
    ttl: int,
    clock: Clock,
) -> RollingRollbackCycleStore:
    return CachedRollingRollbackCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRollbackCycleQuery:
    """Selects rolling rollback cycles. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRollbackCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRollbackCycle]) -> list[RollingRollbackCycle]:
        matched: list[RollingRollbackCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_rollback_cycles(
    store: RollingRollbackCycleStore,
    query: RollingRollbackCycleQuery,
) -> list[RollingRollbackCycle]:
    return query.apply(store.list())


class RollingRollbackCycleAdjuster(Protocol):
    """One step of the rolling rollback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingRollbackCycle, value: float) -> float: ...


@dataclass
class RollingRollbackCycleQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingRollingRollbackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingRollbackCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingRollbackCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollingRollbackCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingRollbackCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingRollbackCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingRollbackCycleEngine:
    """Runs the rolling rollback cycle steps in order and keeps a trace of each."""

    steps: list[RollingRollbackCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingRollbackCycle) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RollingRollbackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_rollback_cycle_engine(flags: Registry) -> RollingRollbackCycleEngine:
    return RollingRollbackCycleEngine(
        steps=[RollingRollbackCycleQuantityOffsetAdjuster(weight=0.11), RoundingRollingRollbackCycleAdjuster(step=0.25), CapRollingRollbackCycleAdjuster(cap=30941.0), FlaggedRollingRollbackCycleAdjuster(flags=flags, flag="rolling-rollback-cycle-capped", percent=3.8), LabelRollingRollbackCycleAdjuster(factors={"online": 1.33, "east": 1.37}), PercentRollingRollbackCycleAdjuster(percent=-8.5)],
        trace=[],
        floor=3.6,
        ceiling=69790.1,
    )


@dataclass
class RollingRollbackCycleReport:
    """Totals of rolling rollback cycles by label."""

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


def build_rolling_rollback_cycle_report(
    title: str,
    items: list[RollingRollbackCycle],
    clock: Clock,
) -> RollingRollbackCycleReport:
    groups: dict[str, list[RollingRollbackCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingRollbackCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return RollingRollbackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_rollback_cycle(score: float) -> str:
    """Names the band a rolling rollback cycle score falls in."""
    if score < 45.7:
        return "elevated"
    if score < 53.5:
        return "watch"
    if score < 70.1:
        return "critical"
    return "low"


def merge_rolling_rollback_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_rollback_cycle_code(code: str) -> str:
    """Puts a rolling rollback cycle code in its canonical RRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRC-"):
        return clean
    return f"RRC-{clean.replace(' ', '-')}"


def rolling_rollback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9616.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9616.0:
            break
        spent += amount
        accepted += 1
    return accepted
