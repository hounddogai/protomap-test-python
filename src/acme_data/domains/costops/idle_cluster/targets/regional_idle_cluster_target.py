"""Regional idle cluster targets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalIdleClusterTargetStatus(StrEnum):
    """Where a regional idle cluster target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalIdleClusterTarget:
    """The record of a regional idle cluster target and its current status."""

    code: str
    label: str
    starts_at: int
    drift: float
    model_id: str
    duration_minutes: int
    amount: float
    rate: float
    checksum: str
    status: RegionalIdleClusterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterTargetStatus) -> bool:
        match self.status:
            case RegionalIdleClusterTargetStatus.IDLE:
                match next_:
                    case RegionalIdleClusterTargetStatus.READY | RegionalIdleClusterTargetStatus.STOPPED:
                        return True
                return False
            case RegionalIdleClusterTargetStatus.WARMING:
                return next_ == RegionalIdleClusterTargetStatus.DRAINING
            case RegionalIdleClusterTargetStatus.READY:
                return next_ == RegionalIdleClusterTargetStatus.DRAINING or next_ == RegionalIdleClusterTargetStatus.STOPPED
            case RegionalIdleClusterTargetStatus.DRAINING:
                match next_:
                    case RegionalIdleClusterTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIdleClusterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.rate + self.amount, 2)

    def copy(self) -> RegionalIdleClusterTarget:
        return RegionalIdleClusterTarget(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            drift=self.drift,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            rate=self.rate,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_idle_cluster_target(code: str, label: str) -> RegionalIdleClusterTarget:
    """Starts a regional idle cluster target in status idle."""
    return RegionalIdleClusterTarget(
        code=code,
        label=label,
        starts_at=0,
        drift=0.0,
        model_id="",
        duration_minutes=0,
        amount=0.0,
        rate=0.0,
        checksum="",
        status=RegionalIdleClusterTargetStatus.IDLE,
    )


class RegionalIdleClusterTargetRule(Protocol):
    """A rule a regional idle cluster target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterTarget) -> list[str]: ...


@dataclass
class RegionalIdleClusterTargetChecksumLengthRule:
    max_length: int

    def check(self, item: RegionalIdleClusterTarget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIdleClusterTargetCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIdleClusterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIdleClusterTargetRequiredChecksumRule:
    message: str

    def check(self, item: RegionalIdleClusterTarget) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterTargetRequiredLabelRule:
    message: str

    def check(self, item: RegionalIdleClusterTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterTargetValidator:
    """Runs every rule of a regional idle cluster target."""

    rules: list[RegionalIdleClusterTargetRule]

    def validate(self, item: RegionalIdleClusterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalIdleClusterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_target_validator() -> RegionalIdleClusterTargetValidator:
    return RegionalIdleClusterTargetValidator(
        rules=[RegionalIdleClusterTargetChecksumLengthRule(max_length=255), RegionalIdleClusterTargetCodePrefixRule(prefix="ACM"), RegionalIdleClusterTargetRequiredChecksumRule(message="regional idle cluster target needs a value"), RegionalIdleClusterTargetRequiredLabelRule(message="regional idle cluster target needs an entry")],
    )


class RegionalIdleClusterTargetStore(Protocol):
    """Keeps regional idle cluster targets by code."""

    def find(self, code: str) -> RegionalIdleClusterTarget | None: ...

    def save(self, item: RegionalIdleClusterTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterTarget]: ...


@dataclass
class MemoryRegionalIdleClusterTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterTarget]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterTarget) -> None:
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

    def list(self) -> list[RegionalIdleClusterTarget]:
        out: list[RegionalIdleClusterTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_target_store() -> RegionalIdleClusterTargetStore:
    return MemoryRegionalIdleClusterTargetStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterTargetStore
    entries: dict[str, RegionalIdleClusterTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterTarget]:
        return self.inner.list()


def new_cached_regional_idle_cluster_target_store(
    inner: MemoryRegionalIdleClusterTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterTargetStore:
    return CachedRegionalIdleClusterTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterTargetQuery:
    """Selects regional idle cluster targets. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterTarget]) -> list[RegionalIdleClusterTarget]:
        matched: list[RegionalIdleClusterTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_targets(
    store: RegionalIdleClusterTargetStore,
    query: RegionalIdleClusterTargetQuery,
) -> list[RegionalIdleClusterTarget]:
    return query.apply(store.list())


@dataclass
class RegionalIdleClusterTargetReport:
    """Totals of regional idle cluster targets by label."""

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


def build_regional_idle_cluster_target_report(
    title: str,
    items: list[RegionalIdleClusterTarget],
    clock: Clock,
) -> RegionalIdleClusterTargetReport:
    groups: dict[str, list[RegionalIdleClusterTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalIdleClusterTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RegionalIdleClusterTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalIdleClusterTargetManager:
    """Moves regional idle cluster targets through their life cycle and keeps a journal of what it did."""

    store: RegionalIdleClusterTargetStore
    validator: RegionalIdleClusterTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIdleClusterTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIdleClusterTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_idle_cluster_target_manager(
    store: RegionalIdleClusterTargetStore,
    clock: Clock,
) -> RegionalIdleClusterTargetManager:
    return RegionalIdleClusterTargetManager(
        store=store,
        validator=default_regional_idle_cluster_target_validator(),
        clock=clock,
        journal=[],
    )


def regional_idle_cluster_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18301.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_idle_cluster_target(score: float) -> str:
    """Names the band a regional idle cluster target score falls in."""
    if score < 3.4:
        return "watch"
    if score < 54.9:
        return "elevated"
    return "critical"


def regional_idle_cluster_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
