"""Legacy dimension thresholds: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDimensionThresholdStatus(StrEnum):
    """Where a legacy dimension threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyDimensionThreshold:
    """A legacy dimension threshold. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    partition: str
    channel: str
    updated_at: int
    sample_rate: float
    attempts: int
    budget: float
    owner_id: str
    grace_days: int
    status: LegacyDimensionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDimensionThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyDimensionThresholdStatus) -> bool:
        match self.status:
            case LegacyDimensionThresholdStatus.PLANNED:
                match next_:
                    case LegacyDimensionThresholdStatus.COMPLETED | LegacyDimensionThresholdStatus.CANCELLED:
                        return True
                return False
            case LegacyDimensionThresholdStatus.SCHEDULED:
                return next_ == LegacyDimensionThresholdStatus.CANCELLED
            case LegacyDimensionThresholdStatus.IN_PROGRESS:
                match next_:
                    case LegacyDimensionThresholdStatus.COMPLETED | LegacyDimensionThresholdStatus.CANCELLED:
                        return True
                return False
            case LegacyDimensionThresholdStatus.COMPLETED:
                match next_:
                    case LegacyDimensionThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDimensionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dimension threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) - self.sample_rate, 2)

    def copy(self) -> LegacyDimensionThreshold:
        return LegacyDimensionThreshold(
            code=self.code,
            title=self.title,
            region=self.region,
            partition=self.partition,
            channel=self.channel,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            budget=self.budget,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_dimension_threshold(code: str, title: str) -> LegacyDimensionThreshold:
    """Starts a legacy dimension threshold in status planned."""
    return LegacyDimensionThreshold(
        code=code,
        title=title,
        region="",
        partition="",
        channel="",
        updated_at=0,
        sample_rate=0.0,
        attempts=0,
        budget=0.0,
        owner_id="",
        grace_days=0,
        status=LegacyDimensionThresholdStatus.PLANNED,
    )


class LegacyDimensionThresholdRule(Protocol):
    """A rule a legacy dimension threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDimensionThreshold) -> list[str]: ...


@dataclass
class LegacyDimensionThresholdAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDimensionThreshold) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyDimensionThresholdRequiredTitleRule:
    message: str

    def check(self, item: LegacyDimensionThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionThresholdRegionLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionThreshold) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDimensionThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDimensionThresholdValidator:
    """Runs every rule of a legacy dimension threshold."""

    rules: list[LegacyDimensionThresholdRule]

    def validate(self, item: LegacyDimensionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyDimensionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDimensionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dimension_threshold_validator() -> LegacyDimensionThresholdValidator:
    return LegacyDimensionThresholdValidator(
        rules=[LegacyDimensionThresholdAttemptsRangeRule(min=120, max=86400), LegacyDimensionThresholdRequiredTitleRule(message="legacy dimension threshold needs a value"), LegacyDimensionThresholdRegionLengthRule(max_length=255), LegacyDimensionThresholdCodePrefixRule(prefix="OPS")],
    )


class LegacyDimensionThresholdStore(Protocol):
    """Keeps legacy dimension thresholds by code."""

    def find(self, code: str) -> LegacyDimensionThreshold | None: ...

    def save(self, item: LegacyDimensionThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDimensionThreshold]: ...


@dataclass
class MemoryLegacyDimensionThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDimensionThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyDimensionThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDimensionThreshold) -> None:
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

    def list(self) -> list[LegacyDimensionThreshold]:
        out: list[LegacyDimensionThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dimension_threshold_store() -> LegacyDimensionThresholdStore:
    return MemoryLegacyDimensionThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyDimensionThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDimensionThresholdStore
    entries: dict[str, LegacyDimensionThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDimensionThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDimensionThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDimensionThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDimensionThreshold]:
        return self.inner.list()


def new_cached_legacy_dimension_threshold_store(
    inner: MemoryLegacyDimensionThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyDimensionThresholdStore:
    return CachedLegacyDimensionThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDimensionThresholdQuery:
    """Selects legacy dimension thresholds. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDimensionThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDimensionThreshold]) -> list[LegacyDimensionThreshold]:
        matched: list[LegacyDimensionThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dimension_thresholds(
    store: LegacyDimensionThresholdStore,
    query: LegacyDimensionThresholdQuery,
) -> list[LegacyDimensionThreshold]:
    return query.apply(store.list())


@dataclass
class LegacyDimensionThresholdView:
    """How screens and exports show a legacy dimension threshold."""

    code_text: str
    title_text: str
    region: str
    partition_text: str
    channel: str
    updated_at_text: str
    sample_rate: str
    attempts: str
    budget: str
    owner_id_text: str
    grace_days_text: str
    status_label: str


def to_legacy_dimension_threshold_view(item: LegacyDimensionThreshold) -> LegacyDimensionThresholdView:
    return LegacyDimensionThresholdView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        region=item.region,
        partition_text=item.partition,
        channel=truncate(item.channel, 120),
        updated_at_text=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        budget=format(item.budget, ".2f"),
        owner_id_text=item.owner_id,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dimension_threshold_views(
    items: list[LegacyDimensionThreshold],
) -> list[LegacyDimensionThresholdView]:
    views: list[LegacyDimensionThresholdView] = []
    for item in items:
        views.append(to_legacy_dimension_threshold_view(item))
    return views


def sum_legacy_dimension_threshold_view(view: LegacyDimensionThresholdView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    return float(parsed_updated_at) + parsed_sample_rate + float(parsed_attempts)


@dataclass
class LegacyDimensionThresholdReport:
    """Totals of legacy dimension thresholds by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_dimension_threshold_report(
    title: str,
    items: list[LegacyDimensionThreshold],
    clock: Clock,
) -> LegacyDimensionThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyDimensionThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDimensionThresholdWorkflow:
    """Moves legacy dimension thresholds through their life cycle and keeps a journal of what it did."""

    store: LegacyDimensionThresholdStore
    validator: LegacyDimensionThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDimensionThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDimensionThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_dimension_threshold_workflow(
    store: LegacyDimensionThresholdStore,
    clock: Clock,
) -> LegacyDimensionThresholdWorkflow:
    return LegacyDimensionThresholdWorkflow(
        store=store,
        validator=default_legacy_dimension_threshold_validator(),
        clock=clock,
        journal=[],
    )


def legacy_dimension_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_legacy_dimension_threshold_code(code: str) -> str:
    """Puts a legacy dimension threshold code in its canonical LDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDT-"):
        return clean
    return f"LDT-{clean.replace(' ', '-')}"


def legacy_dimension_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_dimension_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
