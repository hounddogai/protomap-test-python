"""Tiered chargeback cycles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredChargebackCycleStatus(StrEnum):
    """Where a tiered chargeback cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredChargebackCycle:
    """A tiered chargeback cycle as the chargeback team keeps it."""

    code: str
    name: str
    model_id: str
    expires_at: int
    limit: int
    watermark: int
    bytes_scanned: int
    notes: str
    weight: float
    created_at: int
    dataset_id: str
    status: TieredChargebackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredChargebackCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredChargebackCycleStatus) -> bool:
        match self.status:
            case TieredChargebackCycleStatus.CREATED:
                match next_:
                    case TieredChargebackCycleStatus.VALIDATED | TieredChargebackCycleStatus.RETIRED:
                        return True
                return False
            case TieredChargebackCycleStatus.VALIDATED:
                return next_ == TieredChargebackCycleStatus.RETIRED
            case TieredChargebackCycleStatus.PUBLISHED:
                match next_:
                    case TieredChargebackCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredChargebackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered chargeback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.expires_at) - float(self.watermark), 2)

    def copy(self) -> TieredChargebackCycle:
        return TieredChargebackCycle(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            expires_at=self.expires_at,
            limit=self.limit,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            notes=self.notes,
            weight=self.weight,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_chargeback_cycle(code: str, name: str) -> TieredChargebackCycle:
    """Starts a tiered chargeback cycle in status created."""
    return TieredChargebackCycle(
        code=code,
        name=name,
        model_id="",
        expires_at=0,
        limit=0,
        watermark=0,
        bytes_scanned=0,
        notes="",
        weight=0.0,
        created_at=0,
        dataset_id="",
        status=TieredChargebackCycleStatus.CREATED,
    )


class TieredChargebackCycleRule(Protocol):
    """A rule a tiered chargeback cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredChargebackCycle) -> list[str]: ...


@dataclass
class TieredChargebackCycleCodeLengthRule:
    max_length: int

    def check(self, item: TieredChargebackCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackCycleCodePrefixRule:
    prefix: str

    def check(self, item: TieredChargebackCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredChargebackCycleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredChargebackCycle) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredChargebackCycleAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: TieredChargebackCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is duplicated"]
        return []


@dataclass
class TieredChargebackCycleRequiredModelIdRule:
    message: str

    def check(self, item: TieredChargebackCycle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackCycleModelIdLengthRule:
    max_length: int

    def check(self, item: TieredChargebackCycle) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackCycleValidator:
    """Runs every rule of a tiered chargeback cycle."""

    rules: list[TieredChargebackCycleRule]

    def validate(self, item: TieredChargebackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredChargebackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredChargebackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_chargeback_cycle_validator() -> TieredChargebackCycleValidator:
    return TieredChargebackCycleValidator(
        rules=[TieredChargebackCycleCodeLengthRule(max_length=3600), TieredChargebackCycleCodePrefixRule(prefix="X"), TieredChargebackCycleExpiresAtRangeRule(min=80, max=3600), TieredChargebackCycleAllowedDatasetIdRule(allowed=["fallback", "regional"]), TieredChargebackCycleRequiredModelIdRule(message="tiered chargeback cycle needs this field"), TieredChargebackCycleModelIdLengthRule(max_length=32)],
    )


class TieredChargebackCycleStore(Protocol):
    """Keeps tiered chargeback cycles by code."""

    def find(self, code: str) -> TieredChargebackCycle | None: ...

    def save(self, item: TieredChargebackCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredChargebackCycle]: ...


@dataclass
class MemoryTieredChargebackCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredChargebackCycle]
    order: list[str]

    def find(self, code: str) -> TieredChargebackCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredChargebackCycle) -> None:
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

    def list(self) -> list[TieredChargebackCycle]:
        out: list[TieredChargebackCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_chargeback_cycle_store() -> TieredChargebackCycleStore:
    return MemoryTieredChargebackCycleStore(items={}, order=[])


@dataclass
class CachedTieredChargebackCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredChargebackCycleStore
    entries: dict[str, TieredChargebackCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredChargebackCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredChargebackCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredChargebackCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredChargebackCycle]:
        return self.inner.list()


def new_cached_tiered_chargeback_cycle_store(
    inner: MemoryTieredChargebackCycleStore,
    ttl: int,
    clock: Clock,
) -> TieredChargebackCycleStore:
    return CachedTieredChargebackCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredChargebackCycleQuery:
    """Selects tiered chargeback cycles. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredChargebackCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredChargebackCycle]) -> list[TieredChargebackCycle]:
        matched: list[TieredChargebackCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_chargeback_cycles(
    store: TieredChargebackCycleStore,
    query: TieredChargebackCycleQuery,
) -> list[TieredChargebackCycle]:
    return query.apply(store.list())


class TieredChargebackCycleModifier(Protocol):
    """One step of the tiered chargeback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredChargebackCycle, value: float) -> float: ...


@dataclass
class RoundingTieredChargebackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredChargebackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredChargebackCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredChargebackCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredChargebackCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredChargebackCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredChargebackCycleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: TieredChargebackCycle, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredChargebackCycleEngine:
    """Runs the tiered chargeback cycle steps in order and keeps a trace of each."""

    steps: list[TieredChargebackCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredChargebackCycle) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredChargebackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_chargeback_cycle_engine() -> TieredChargebackCycleEngine:
    return TieredChargebackCycleEngine(
        steps=[RoundingTieredChargebackCycleAdjuster(step=0.05), MinimumTieredChargebackCycleAdjuster(minimum=8.0), CapTieredChargebackCycleAdjuster(cap=26315.0), TieredChargebackCycleWeightOffsetAdjuster(weight=1.16)],
        trace=[],
        floor=1.0,
        ceiling=27230.6,
    )


@dataclass
class TieredChargebackCycleReport:
    """Totals of tiered chargeback cycles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_tiered_chargeback_cycle_report(
    title: str,
    items: list[TieredChargebackCycle],
    clock: Clock,
) -> TieredChargebackCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredChargebackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_chargeback_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_chargeback_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_chargeback_cycle_code(code: str) -> str:
    """Puts a tiered chargeback cycle code in its canonical TCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCC-"):
        return clean
    return f"TCC-{clean.replace(' ', '-')}"


def probe_tiered_chargeback_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-chargeback-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
