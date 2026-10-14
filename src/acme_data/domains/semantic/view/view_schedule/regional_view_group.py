"""Regional view groups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_variance.cache_entry_adjustment import CacheEntryAdjustment
from acme_data.domains.semantic.cache_entry.entry_variance.default_cache_entry_threshold import (
    normalize_default_cache_entry_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalViewGroupStatus(StrEnum):
    """Where a regional view group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalViewGroup:
    """A regional view group. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    limit: int
    unit: str
    threshold: float
    row_count: int
    grace_days: int
    status: RegionalViewGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewGroupStatus) -> bool:
        match self.status:
            case RegionalViewGroupStatus.REQUESTED:
                return next_ == RegionalViewGroupStatus.GRANTED
            case RegionalViewGroupStatus.GRANTED:
                match next_:
                    case RegionalViewGroupStatus.REVOKED | RegionalViewGroupStatus.EXPIRED:
                        return True
                return False
            case RegionalViewGroupStatus.REVOKED:
                return next_ == RegionalViewGroupStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalViewGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.row_count) * float(self.limit), 2)

    def copy(self) -> RegionalViewGroup:
        return RegionalViewGroup(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            limit=self.limit,
            unit=self.unit,
            threshold=self.threshold,
            row_count=self.row_count,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_view_group(code: str, label: str) -> RegionalViewGroup:
    """Starts a regional view group in status requested."""
    return RegionalViewGroup(
        code=code,
        label=label,
        created_at=0,
        limit=0,
        unit="",
        threshold=0.0,
        row_count=0,
        grace_days=0,
        status=RegionalViewGroupStatus.REQUESTED,
    )


class RegionalViewGroupRule(Protocol):
    """A rule a regional view group must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewGroup) -> list[str]: ...


@dataclass
class RegionalViewGroupRequiredCodeRule:
    message: str

    def check(self, item: RegionalViewGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewGroupUnitLengthRule:
    max_length: int

    def check(self, item: RegionalViewGroup) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewGroupCodePrefixRule:
    prefix: str

    def check(self, item: RegionalViewGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalViewGroupRequiredLabelRule:
    message: str

    def check(self, item: RegionalViewGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewGroupCodeLengthRule:
    max_length: int

    def check(self, item: RegionalViewGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalViewGroupValidator:
    """Runs every rule of a regional view group."""

    rules: list[RegionalViewGroupRule]

    def validate(self, item: RegionalViewGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_group_validator() -> RegionalViewGroupValidator:
    return RegionalViewGroupValidator(
        rules=[RegionalViewGroupRequiredCodeRule(message="regional view group needs this field"), RegionalViewGroupUnitLengthRule(max_length=1000), RegionalViewGroupCodePrefixRule(prefix="REF"), RegionalViewGroupRequiredLabelRule(message="regional view group needs a value"), RegionalViewGroupCodeLengthRule(max_length=1000)],
    )


class RegionalViewGroupStore(Protocol):
    """Keeps regional view groups by code."""

    def find(self, code: str) -> RegionalViewGroup | None: ...

    def save(self, item: RegionalViewGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewGroup]: ...


@dataclass
class MemoryRegionalViewGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewGroup]
    order: list[str]

    def find(self, code: str) -> RegionalViewGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewGroup) -> None:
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

    def list(self) -> list[RegionalViewGroup]:
        out: list[RegionalViewGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_group_store() -> RegionalViewGroupStore:
    return MemoryRegionalViewGroupStore(items={}, order=[])


@dataclass
class CachedRegionalViewGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewGroupStore
    entries: dict[str, RegionalViewGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewGroup]:
        return self.inner.list()


def new_cached_regional_view_group_store(
    inner: MemoryRegionalViewGroupStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewGroupStore:
    return CachedRegionalViewGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RegionalViewGroupQuery:
    """Selects regional view groups. Empty fields match all."""

    unit: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewGroup]) -> list[RegionalViewGroup]:
        matched: list[RegionalViewGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_groups(
    store: RegionalViewGroupStore,
    query: RegionalViewGroupQuery,
) -> list[RegionalViewGroup]:
    return query.apply(store.list())


class RegionalViewGroupStep(Protocol):
    """One step of the regional view group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalViewGroup, value: float) -> float: ...


@dataclass
class FlaggedRegionalViewGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalViewGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalViewGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalViewGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalViewGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalViewGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalViewGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalViewGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalViewGroupLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RegionalViewGroup, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RegionalViewGroupEngine:
    """Runs the regional view group steps in order and keeps a trace of each."""

    steps: list[RegionalViewGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalViewGroup) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[RegionalViewGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_view_group_engine(flags: Registry) -> RegionalViewGroupEngine:
    return RegionalViewGroupEngine(
        steps=[FlaggedRegionalViewGroupAdjuster(flags=flags, flag="regional-view-group-default", percent=6.0), RoundingRegionalViewGroupAdjuster(step=0.25), MinimumRegionalViewGroupAdjuster(minimum=4.1), TieredRegionalViewGroupAdjuster(bounds=[5846.0, 6481.0, 7470.0], rates=[1.06, 1.18, 1.17]), RegionalViewGroupLimitOffsetAdjuster(weight=0.28)],
        trace=[],
        floor=2.1,
        ceiling=78177.8,
    )


@dataclass
class RegionalViewGroupReport:
    """Totals of regional view groups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_view_group_report(
    title: str,
    items: list[RegionalViewGroup],
    clock: Clock,
) -> RegionalViewGroupReport:
    groups: dict[str, list[RegionalViewGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalViewGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RegionalViewGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalViewGroupDesk:
    """Moves regional view groups through their life cycle and keeps a journal of what it did."""

    store: RegionalViewGroupStore
    validator: RegionalViewGroupValidator
    clock: Clock
    journal: list[str]
    engine: RegionalViewGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view group {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalViewGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalViewGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional view group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_view_group_desk(
    store: RegionalViewGroupStore,
    clock: Clock,
    flags: Registry,
) -> RegionalViewGroupDesk:
    return RegionalViewGroupDesk(
        store=store,
        validator=default_regional_view_group_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_view_group_engine(flags),
    )


def probe_regional_view_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-view-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_view_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_adjustments_for_group(items: list[CacheEntryAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_regional_view_groups_from_adjustment(items: list[CacheEntryAdjustment]) -> list[RegionalViewGroup]:
    out: list[RegionalViewGroup] = []
    for item in items:
        derived = new_regional_view_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_regional_view_group(item: RegionalViewGroup) -> str:
    return normalize_default_cache_entry_threshold_code(item.code)
