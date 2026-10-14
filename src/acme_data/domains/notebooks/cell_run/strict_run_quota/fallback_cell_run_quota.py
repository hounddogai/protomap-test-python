"""Fallback cell run quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCellRunQuotaStatus(StrEnum):
    """Where a fallback cell run quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackCellRunQuota:
    """A fallback cell run quota. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    capacity: int
    null_ratio: float
    source: str
    minimum: float
    reviewer: str
    label: str
    description: str
    maximum: float
    status: FallbackCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunQuotaStatus) -> bool:
        match self.status:
            case FallbackCellRunQuotaStatus.OPEN:
                match next_:
                    case FallbackCellRunQuotaStatus.RESOLVED | FallbackCellRunQuotaStatus.ARCHIVED:
                        return True
                return False
            case FallbackCellRunQuotaStatus.IN_REVIEW:
                return next_ == FallbackCellRunQuotaStatus.RESOLVED or next_ == FallbackCellRunQuotaStatus.REOPENED
            case FallbackCellRunQuotaStatus.RESOLVED:
                match next_:
                    case FallbackCellRunQuotaStatus.REOPENED | FallbackCellRunQuotaStatus.ARCHIVED:
                        return True
                return False
            case FallbackCellRunQuotaStatus.REOPENED:
                return next_ == FallbackCellRunQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback cell run quota'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) + self.minimum, 2)

    def copy(self) -> FallbackCellRunQuota:
        return FallbackCellRunQuota(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            source=self.source,
            minimum=self.minimum,
            reviewer=self.reviewer,
            label=self.label,
            description=self.description,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_cell_run_quota(code: str, name: str) -> FallbackCellRunQuota:
    """Starts a fallback cell run quota in status open."""
    return FallbackCellRunQuota(
        code=code,
        name=name,
        model_id="",
        capacity=0,
        null_ratio=0.0,
        source="",
        minimum=0.0,
        reviewer="",
        label="",
        description="",
        maximum=0.0,
        status=FallbackCellRunQuotaStatus.OPEN,
    )


class FallbackCellRunQuotaRule(Protocol):
    """A rule a fallback cell run quota must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunQuota) -> list[str]: ...


@dataclass
class FallbackCellRunQuotaRequiredSourceRule:
    message: str

    def check(self, item: FallbackCellRunQuota) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunQuotaAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: FallbackCellRunQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is expired"]
        return []


@dataclass
class FallbackCellRunQuotaSourceLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunQuota) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunQuotaMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCellRunQuota) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunQuotaValidator:
    """Runs every rule of a fallback cell run quota."""

    rules: list[FallbackCellRunQuotaRule]

    def validate(self, item: FallbackCellRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCellRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_quota_validator() -> FallbackCellRunQuotaValidator:
    return FallbackCellRunQuotaValidator(
        rules=[FallbackCellRunQuotaRequiredSourceRule(message="fallback cell run quota needs this field"), FallbackCellRunQuotaAllowedReviewerRule(allowed=[]), FallbackCellRunQuotaSourceLengthRule(max_length=86400), FallbackCellRunQuotaMaximumRangeRule(min=9.9, max=4386.8)],
    )


class FallbackCellRunQuotaStore(Protocol):
    """Keeps fallback cell run quotas by code."""

    def find(self, code: str) -> FallbackCellRunQuota | None: ...

    def save(self, item: FallbackCellRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunQuota]: ...


@dataclass
class MemoryFallbackCellRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunQuota]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunQuota) -> None:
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

    def list(self) -> list[FallbackCellRunQuota]:
        out: list[FallbackCellRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_quota_store() -> FallbackCellRunQuotaStore:
    return MemoryFallbackCellRunQuotaStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunQuotaStore
    entries: dict[str, FallbackCellRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunQuota]:
        return self.inner.list()


def new_cached_fallback_cell_run_quota_store(
    inner: MemoryFallbackCellRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunQuotaStore:
    return CachedFallbackCellRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunQuotaQuery:
    """Selects fallback cell run quotas. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunQuota]) -> list[FallbackCellRunQuota]:
        matched: list[FallbackCellRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_quotas(
    store: FallbackCellRunQuotaStore,
    query: FallbackCellRunQuotaQuery,
) -> list[FallbackCellRunQuota]:
    return query.apply(store.list())


class FallbackCellRunQuotaModifier(Protocol):
    """One step of the fallback cell run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCellRunQuota, value: float) -> float: ...


@dataclass
class PercentFallbackCellRunQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCellRunQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackCellRunQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackCellRunQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackCellRunQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCellRunQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackCellRunQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCellRunQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackCellRunQuotaEngine:
    """Runs the fallback cell run quota steps in order and keeps a trace of each."""

    steps: list[FallbackCellRunQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackCellRunQuota) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[FallbackCellRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_cell_run_quota_engine(flags: Registry) -> FallbackCellRunQuotaEngine:
    return FallbackCellRunQuotaEngine(
        steps=[PercentFallbackCellRunQuotaAdjuster(percent=18.7), MinimumFallbackCellRunQuotaAdjuster(minimum=35.3), FlaggedFallbackCellRunQuotaAdjuster(flags=flags, flag="fallback-cell-run-quota-legacy", percent=5.1), CapFallbackCellRunQuotaAdjuster(cap=31263.0)],
        trace=[],
        floor=0.6,
        ceiling=58496.4,
    )


@dataclass
class FallbackCellRunQuotaReport:
    """Totals of fallback cell run quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_cell_run_quota_report(
    title: str,
    items: list[FallbackCellRunQuota],
    clock: Clock,
) -> FallbackCellRunQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCellRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackCellRunQuotaCoordinator:
    """Moves fallback cell run quotas through their life cycle and keeps a journal of what it did."""

    store: FallbackCellRunQuotaStore
    validator: FallbackCellRunQuotaValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCellRunQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCellRunQuotaStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCellRunQuotaStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run quota {code} not found")
        result = self.engine.run(item)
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


def new_fallback_cell_run_quota_coordinator(
    store: FallbackCellRunQuotaStore,
    clock: Clock,
    flags: Registry,
) -> FallbackCellRunQuotaCoordinator:
    return FallbackCellRunQuotaCoordinator(
        store=store,
        validator=default_fallback_cell_run_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_cell_run_quota_engine(flags),
    )


def merge_fallback_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_cell_run_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_cell_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30764.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30764.0:
            break
        spent += amount
        accepted += 1
    return accepted
