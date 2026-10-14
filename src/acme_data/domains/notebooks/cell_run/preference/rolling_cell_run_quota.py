"""Rolling cell run quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingCellRunQuotaStatus(StrEnum):
    """Where a rolling cell run quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingCellRunQuota:
    """The record of a rolling cell run quota and its current status."""

    code: str
    label: str
    locale: str
    expires_at: int
    region: str
    created_at: int
    sequence: int
    category: str
    dataset_id: str
    duration_minutes: int
    status: RollingCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCellRunQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingCellRunQuotaStatus) -> bool:
        match self.status:
            case RollingCellRunQuotaStatus.OPEN:
                return next_ == RollingCellRunQuotaStatus.RESOLVED or next_ == RollingCellRunQuotaStatus.ARCHIVED
            case RollingCellRunQuotaStatus.IN_REVIEW:
                return next_ == RollingCellRunQuotaStatus.REOPENED or next_ == RollingCellRunQuotaStatus.ARCHIVED
            case RollingCellRunQuotaStatus.RESOLVED:
                match next_:
                    case RollingCellRunQuotaStatus.ARCHIVED:
                        return True
                return False
            case RollingCellRunQuotaStatus.REOPENED:
                return next_ == RollingCellRunQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling cell run quota'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.created_at) * float(self.sequence), 2)

    def copy(self) -> RollingCellRunQuota:
        return RollingCellRunQuota(
            code=self.code,
            label=self.label,
            locale=self.locale,
            expires_at=self.expires_at,
            region=self.region,
            created_at=self.created_at,
            sequence=self.sequence,
            category=self.category,
            dataset_id=self.dataset_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_cell_run_quota(code: str, label: str) -> RollingCellRunQuota:
    """Starts a rolling cell run quota in status open."""
    return RollingCellRunQuota(
        code=code,
        label=label,
        locale="",
        expires_at=0,
        region="",
        created_at=0,
        sequence=0,
        category="",
        dataset_id="",
        duration_minutes=0,
        status=RollingCellRunQuotaStatus.OPEN,
    )


class RollingCellRunQuotaRule(Protocol):
    """A rule a rolling cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: RollingCellRunQuota) -> list[str]: ...


@dataclass
class RollingCellRunQuotaRequiredLabelRule:
    message: str

    def check(self, item: RollingCellRunQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCellRunQuotaCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingCellRunQuota) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCellRunQuotaRequiredRegionRule:
    message: str

    def check(self, item: RollingCellRunQuota) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCellRunQuotaValidator:
    """Runs every rule of a rolling cell run quota."""

    rules: list[RollingCellRunQuotaRule]

    def validate(self, item: RollingCellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cell_run_quota_validator() -> RollingCellRunQuotaValidator:
    return RollingCellRunQuotaValidator(
        rules=[RollingCellRunQuotaRequiredLabelRule(message="rolling cell run quota needs a value"), RollingCellRunQuotaCreatedAtRangeRule(min=16, max=32), RollingCellRunQuotaRequiredRegionRule(message="rolling cell run quota needs an entry")],
    )


class RollingCellRunQuotaStore(Protocol):
    """Keeps rolling cell run quotas by code."""

    def find(self, code: str) -> RollingCellRunQuota | None: ...

    def save(self, item: RollingCellRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCellRunQuota]: ...


@dataclass
class MemoryRollingCellRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCellRunQuota]
    order: list[str]

    def find(self, code: str) -> RollingCellRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCellRunQuota) -> None:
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

    def list(self) -> list[RollingCellRunQuota]:
        out: list[RollingCellRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cell_run_quota_store() -> RollingCellRunQuotaStore:
    return MemoryRollingCellRunQuotaStore(items={}, order=[])


@dataclass
class CachedRollingCellRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCellRunQuotaStore
    entries: dict[str, RollingCellRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCellRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCellRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCellRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCellRunQuota]:
        return self.inner.list()


def new_cached_rolling_cell_run_quota_store(
    inner: MemoryRollingCellRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> RollingCellRunQuotaStore:
    return CachedRollingCellRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCellRunQuotaQuery:
    """Selects rolling cell run quotas. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCellRunQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCellRunQuota]) -> list[RollingCellRunQuota]:
        matched: list[RollingCellRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cell_run_quotas(
    store: RollingCellRunQuotaStore,
    query: RollingCellRunQuotaQuery,
) -> list[RollingCellRunQuota]:
    return query.apply(store.list())


class RollingCellRunQuotaAdjuster(Protocol):
    """One step of the rolling cell run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCellRunQuota, value: float) -> float: ...


@dataclass
class PercentRollingCellRunQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingCellRunQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingCellRunQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingCellRunQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingCellRunQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingCellRunQuotaExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RollingCellRunQuota, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RollingCellRunQuotaEngine:
    """Runs the rolling cell run quota steps in order and keeps a trace of each."""

    steps: list[RollingCellRunQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCellRunQuota) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RollingCellRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_cell_run_quota_engine(flags: Registry) -> RollingCellRunQuotaEngine:
    return RollingCellRunQuotaEngine(
        steps=[PercentRollingCellRunQuotaAdjuster(percent=22.3), RoundingRollingCellRunQuotaAdjuster(step=1.0), FlaggedRollingCellRunQuotaAdjuster(flags=flags, flag="rolling-cell-run-quota-rolling", percent=6.7), MinimumRollingCellRunQuotaAdjuster(minimum=44.5), TieredRollingCellRunQuotaAdjuster(bounds=[455.0, 3790.0, 9396.0], rates=[1.03, 0.84, 1.09]), RollingCellRunQuotaExpiresAtOffsetAdjuster(weight=0.93)],
        trace=[],
        floor=0.2,
        ceiling=90376.1,
    )


@dataclass
class RollingCellRunQuotaReport:
    """Totals of rolling cell run quotas by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rolling_cell_run_quota_report(
    title: str,
    items: list[RollingCellRunQuota],
    clock: Clock,
) -> RollingCellRunQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingCellRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingCellRunQuotaCoordinator:
    """Moves rolling cell run quotas through their life cycle and keeps a journal of what it did."""

    store: RollingCellRunQuotaStore
    validator: RollingCellRunQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RollingCellRunQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCellRunQuotaStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCellRunQuotaStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_cell_run_quota_coordinator(
    store: RollingCellRunQuotaStore,
    clock: Clock,
    flags: Registry,
) -> RollingCellRunQuotaCoordinator:
    return RollingCellRunQuotaCoordinator(
        store=store,
        validator=default_rolling_cell_run_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_cell_run_quota_engine(flags),
    )


def classify_rolling_cell_run_quota(score: float) -> str:
    """Names the band a rolling cell run quota score falls in."""
    if score < 20.4:
        return "medium"
    if score < 28.0:
        return "critical"
    if score < 31.1:
        return "minimal"
    if score < 38.1:
        return "low"
    return "high"


def merge_rolling_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_cell_run_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_cell_run_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
