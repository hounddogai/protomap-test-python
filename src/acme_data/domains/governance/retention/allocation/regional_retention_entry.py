"""Regional retention entries: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.draft.global_purpose_audit import global_purpose_audit_weight
from acme_data.domains.governance.purpose.draft.purpose_threshold import PurposeThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalRetentionEntryStatus(StrEnum):
    """Where a regional retention entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalRetentionEntry:
    """A regional retention entry. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    rate: float
    updated_at: int
    column: str
    status: RegionalRetentionEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRetentionEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalRetentionEntryStatus) -> bool:
        match self.status:
            case RegionalRetentionEntryStatus.OPEN:
                match next_:
                    case RegionalRetentionEntryStatus.IN_REVIEW | RegionalRetentionEntryStatus.RESOLVED:
                        return True
                return False
            case RegionalRetentionEntryStatus.IN_REVIEW:
                match next_:
                    case RegionalRetentionEntryStatus.ARCHIVED:
                        return True
                return False
            case RegionalRetentionEntryStatus.RESOLVED:
                match next_:
                    case RegionalRetentionEntryStatus.ARCHIVED:
                        return True
                return False
            case RegionalRetentionEntryStatus.REOPENED:
                match next_:
                    case RegionalRetentionEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRetentionEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional retention entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.updated_at) * self.ratio, 2)

    def copy(self) -> RegionalRetentionEntry:
        return RegionalRetentionEntry(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            rate=self.rate,
            updated_at=self.updated_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_retention_entry(code: str, title: str) -> RegionalRetentionEntry:
    """Starts a regional retention entry in status open."""
    return RegionalRetentionEntry(
        code=code,
        title=title,
        ratio=0.0,
        rate=0.0,
        updated_at=0,
        column="",
        status=RegionalRetentionEntryStatus.OPEN,
    )


class RegionalRetentionEntryRule(Protocol):
    """A rule a regional retention entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRetentionEntry) -> list[str]: ...


@dataclass
class RegionalRetentionEntryRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalRetentionEntryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RegionalRetentionEntryRequiredTitleRule:
    message: str

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRetentionEntryRequiredColumnRule:
    message: str

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRetentionEntryTitleLengthRule:
    max_length: int

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRetentionEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalRetentionEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class RegionalRetentionEntryValidator:
    """Runs every rule of a regional retention entry."""

    rules: list[RegionalRetentionEntryRule]

    def validate(self, item: RegionalRetentionEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRetentionEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRetentionEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_retention_entry_validator() -> RegionalRetentionEntryValidator:
    return RegionalRetentionEntryValidator(
        rules=[RegionalRetentionEntryRatioRangeRule(min=3.4, max=2334.7), RegionalRetentionEntryUpdatedAtRangeRule(min=120, max=3600), RegionalRetentionEntryRequiredTitleRule(message="regional retention entry needs a value"), RegionalRetentionEntryRequiredColumnRule(message="regional retention entry needs a value"), RegionalRetentionEntryTitleLengthRule(max_length=3600), RegionalRetentionEntryAllowedCodeRule(allowed=["lenient", "batched"])],
    )


class RegionalRetentionEntryStore(Protocol):
    """Keeps regional retention entries by code."""

    def find(self, code: str) -> RegionalRetentionEntry | None: ...

    def save(self, item: RegionalRetentionEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRetentionEntry]: ...


@dataclass
class MemoryRegionalRetentionEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRetentionEntry]
    order: list[str]

    def find(self, code: str) -> RegionalRetentionEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRetentionEntry) -> None:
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

    def list(self) -> list[RegionalRetentionEntry]:
        out: list[RegionalRetentionEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_retention_entry_store() -> RegionalRetentionEntryStore:
    return MemoryRegionalRetentionEntryStore(items={}, order=[])


@dataclass
class CachedRegionalRetentionEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRetentionEntryStore
    entries: dict[str, RegionalRetentionEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRetentionEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRetentionEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRetentionEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRetentionEntry]:
        return self.inner.list()


def new_cached_regional_retention_entry_store(
    inner: MemoryRegionalRetentionEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalRetentionEntryStore:
    return CachedRegionalRetentionEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRetentionEntryQuery:
    """Selects regional retention entries. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRetentionEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRetentionEntry]) -> list[RegionalRetentionEntry]:
        matched: list[RegionalRetentionEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_retention_entries(
    store: RegionalRetentionEntryStore,
    query: RegionalRetentionEntryQuery,
) -> list[RegionalRetentionEntry]:
    return query.apply(store.list())


class RegionalRetentionEntryModifier(Protocol):
    """One step of the regional retention entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRetentionEntry, value: float) -> float: ...


@dataclass
class FlaggedRegionalRetentionEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRetentionEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalRetentionEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRetentionEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleRegionalRetentionEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalRetentionEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalRetentionEntryEngine:
    """Runs the regional retention entry steps in order and keeps a trace of each."""

    steps: list[RegionalRetentionEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalRetentionEntry) -> float:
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

    def evaluate_all(self, items: list[RegionalRetentionEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_retention_entry_engine(flags: Registry) -> RegionalRetentionEntryEngine:
    return RegionalRetentionEntryEngine(
        steps=[FlaggedRegionalRetentionEntryAdjuster(flags=flags, flag="regional-retention-entry-scheduled", percent=2.2), RoundingRegionalRetentionEntryAdjuster(step=1.0), TitleRegionalRetentionEntryAdjuster(factors={"retail": 0.92, "north": 1.08})],
        trace=[],
        floor=1.0,
        ceiling=23430.9,
    )


@dataclass
class RegionalRetentionEntryView:
    """How screens and exports show a regional retention entry."""

    code: str
    title: str
    ratio: str
    rate: str
    updated_at_text: str
    column: str
    status_label: str


def to_regional_retention_entry_view(item: RegionalRetentionEntry) -> RegionalRetentionEntryView:
    return RegionalRetentionEntryView(
        code=truncate(item.code, 120),
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        updated_at_text=str(item.updated_at),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_regional_retention_entry_views(items: list[RegionalRetentionEntry]) -> list[RegionalRetentionEntryView]:
    views: list[RegionalRetentionEntryView] = []
    for item in items:
        views.append(to_regional_retention_entry_view(item))
    return views


def sum_regional_retention_entry_view(view: RegionalRetentionEntryView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_ratio + parsed_rate + float(parsed_updated_at)


def merge_regional_retention_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_retention_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-retention-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_retention_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_purpose_thresholds_for_entry(items: list[PurposeThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_retention_entries_from_threshold(items: list[PurposeThreshold]) -> list[RegionalRetentionEntry]:
    out: list[RegionalRetentionEntry] = []
    for item in items:
        derived = new_regional_retention_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_regional_retention_entry(item: RegionalRetentionEntry) -> float:
    return global_purpose_audit_weight(9, True)
