"""Regional cache entry variances: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rollup.strict_join_path_profile import (
    StrictJoinPathProfile,
    classify_strict_join_path_profile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCacheEntryVarianceStatus(StrEnum):
    """Where a regional cache entry variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalCacheEntryVariance:
    """One regional cache entry variance, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    batch_size: int
    active: bool
    rate: float
    description: str
    name: str
    partition: str
    amount: float
    status: RegionalCacheEntryVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryVarianceStatus) -> bool:
        match self.status:
            case RegionalCacheEntryVarianceStatus.IDLE:
                match next_:
                    case RegionalCacheEntryVarianceStatus.STOPPED:
                        return True
                return False
            case RegionalCacheEntryVarianceStatus.WARMING:
                return next_ == RegionalCacheEntryVarianceStatus.DRAINING
            case RegionalCacheEntryVarianceStatus.READY:
                match next_:
                    case RegionalCacheEntryVarianceStatus.DRAINING | RegionalCacheEntryVarianceStatus.STOPPED:
                        return True
                return False
            case RegionalCacheEntryVarianceStatus.DRAINING:
                return next_ == RegionalCacheEntryVarianceStatus.STOPPED
        return False

    def move_to(self, next_: RegionalCacheEntryVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional cache entry variance'} {self.code}"

    def projected_total(self) -> float:
        return round(self.amount - self.rate, 2)

    def copy(self) -> RegionalCacheEntryVariance:
        return RegionalCacheEntryVariance(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            batch_size=self.batch_size,
            active=self.active,
            rate=self.rate,
            description=self.description,
            name=self.name,
            partition=self.partition,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_cache_entry_variance(code: str, label: str) -> RegionalCacheEntryVariance:
    """Starts a regional cache entry variance in status idle."""
    return RegionalCacheEntryVariance(
        code=code,
        label=label,
        model_id="",
        batch_size=0,
        active=False,
        rate=0.0,
        description="",
        name="",
        partition="",
        amount=0.0,
        status=RegionalCacheEntryVarianceStatus.IDLE,
    )


class RegionalCacheEntryVarianceRule(Protocol):
    """A rule a regional cache entry variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCacheEntryVariance) -> list[str]: ...


@dataclass
class RegionalCacheEntryVarianceDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryVariance) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCacheEntryVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCacheEntryVarianceRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCacheEntryVariance) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RegionalCacheEntryVarianceValidator:
    """Runs every rule of a regional cache entry variance."""

    rules: list[RegionalCacheEntryVarianceRule]

    def validate(self, item: RegionalCacheEntryVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCacheEntryVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCacheEntryVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cache_entry_variance_validator() -> RegionalCacheEntryVarianceValidator:
    return RegionalCacheEntryVarianceValidator(
        rules=[RegionalCacheEntryVarianceDescriptionLengthRule(max_length=80), RegionalCacheEntryVarianceCodePrefixRule(prefix="OPS"), RegionalCacheEntryVarianceRateRangeRule(min=9.5, max=4536.9)],
    )


class RegionalCacheEntryVarianceStore(Protocol):
    """Keeps regional cache entry variances by code."""

    def find(self, code: str) -> RegionalCacheEntryVariance | None: ...

    def save(self, item: RegionalCacheEntryVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCacheEntryVariance]: ...


@dataclass
class MemoryRegionalCacheEntryVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCacheEntryVariance]
    order: list[str]

    def find(self, code: str) -> RegionalCacheEntryVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCacheEntryVariance) -> None:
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

    def list(self) -> list[RegionalCacheEntryVariance]:
        out: list[RegionalCacheEntryVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cache_entry_variance_store() -> RegionalCacheEntryVarianceStore:
    return MemoryRegionalCacheEntryVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalCacheEntryVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCacheEntryVarianceStore
    entries: dict[str, RegionalCacheEntryVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCacheEntryVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCacheEntryVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCacheEntryVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCacheEntryVariance]:
        return self.inner.list()


def new_cached_regional_cache_entry_variance_store(
    inner: MemoryRegionalCacheEntryVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalCacheEntryVarianceStore:
    return CachedRegionalCacheEntryVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCacheEntryVarianceQuery:
    """Selects regional cache entry variances. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCacheEntryVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCacheEntryVariance]) -> list[RegionalCacheEntryVariance]:
        matched: list[RegionalCacheEntryVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cache_entry_variances(
    store: RegionalCacheEntryVarianceStore,
    query: RegionalCacheEntryVarianceQuery,
) -> list[RegionalCacheEntryVariance]:
    return query.apply(store.list())


@dataclass
class RegionalCacheEntryVarianceReport:
    """Totals of regional cache entry variances by label."""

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


def build_regional_cache_entry_variance_report(
    title: str,
    items: list[RegionalCacheEntryVariance],
    clock: Clock,
) -> RegionalCacheEntryVarianceReport:
    groups: dict[str, list[RegionalCacheEntryVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCacheEntryVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return RegionalCacheEntryVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCacheEntryVarianceDesk:
    """Moves regional cache entry variances through their life cycle and keeps a journal of what it did."""

    store: RegionalCacheEntryVarianceStore
    validator: RegionalCacheEntryVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCacheEntryVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCacheEntryVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_cache_entry_variance_desk(
    store: RegionalCacheEntryVarianceStore,
    clock: Clock,
) -> RegionalCacheEntryVarianceDesk:
    return RegionalCacheEntryVarianceDesk(
        store=store,
        validator=default_regional_cache_entry_variance_validator(),
        clock=clock,
        journal=[],
    )


def regional_cache_entry_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63036.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63036.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_cache_entry_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_cache_entry_variance(score: float) -> str:
    """Names the band a regional cache entry variance score falls in."""
    if score < 51.9:
        return "elevated"
    if score < 65.0:
        return "medium"
    if score < 90.9:
        return "minimal"
    return "critical"


def summarize_strict_join_path_profiles_for_variance(items: list[StrictJoinPathProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_regional_cache_entry_variances_from_profile(
    items: list[StrictJoinPathProfile],
) -> list[RegionalCacheEntryVariance]:
    out: list[RegionalCacheEntryVariance] = []
    for item in items:
        derived = new_regional_cache_entry_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_regional_cache_entry_variance(item: RegionalCacheEntryVariance) -> str:
    return classify_strict_join_path_profile(item.projected_total())
