"""Regional access request entries: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.exception.manual_access_request_variance import (
    ManualAccessRequestVariance,
    manual_access_request_variance_weight,
)
from acme_data.domains.governance.masking_rule.allocation.rolling_masking_rule_ledger import (
    classify_rolling_masking_rule_ledger,
)
from acme_data.domains.governance.masking_rule.allocation.seasonal_masking_rule_allocation import (
    SeasonalMaskingRuleAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RegionalAccessRequestEntryStatus(StrEnum):
    """Where a regional access request entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalAccessRequestEntry:
    """The record of a regional access request entry and its current status."""

    code: str
    title: str
    duration_minutes: int
    label: str
    schema_version: int
    ceiling: float
    timezone: str
    summary: str
    margin: float
    segment: str
    floor_value: float
    status: RegionalAccessRequestEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAccessRequestEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalAccessRequestEntryStatus) -> bool:
        match self.status:
            case RegionalAccessRequestEntryStatus.DRAFT:
                match next_:
                    case RegionalAccessRequestEntryStatus.SUSPENDED:
                        return True
                return False
            case RegionalAccessRequestEntryStatus.PENDING:
                return next_ == RegionalAccessRequestEntryStatus.ACTIVE or next_ == RegionalAccessRequestEntryStatus.CLOSED
            case RegionalAccessRequestEntryStatus.ACTIVE:
                match next_:
                    case RegionalAccessRequestEntryStatus.CLOSED:
                        return True
                return False
            case RegionalAccessRequestEntryStatus.SUSPENDED:
                match next_:
                    case RegionalAccessRequestEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAccessRequestEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional access request entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'regional access request entry'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.schema_version) - float(self.duration_minutes), 2)

    def copy(self) -> RegionalAccessRequestEntry:
        return RegionalAccessRequestEntry(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            label=self.label,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            timezone=self.timezone,
            summary=self.summary,
            margin=self.margin,
            segment=self.segment,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_access_request_entry(code: str, title: str) -> RegionalAccessRequestEntry:
    """Starts a regional access request entry in status draft."""
    return RegionalAccessRequestEntry(
        code=code,
        title=title,
        duration_minutes=0,
        label="",
        schema_version=0,
        ceiling=0.0,
        timezone="",
        summary="",
        margin=0.0,
        segment="",
        floor_value=0.0,
        status=RegionalAccessRequestEntryStatus.DRAFT,
    )


class RegionalAccessRequestEntryRule(Protocol):
    """A rule a regional access request entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAccessRequestEntry) -> list[str]: ...


@dataclass
class RegionalAccessRequestEntryRequiredTitleRule:
    message: str

    def check(self, item: RegionalAccessRequestEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAccessRequestEntryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalAccessRequestEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalAccessRequestEntryTitleLengthRule:
    max_length: int

    def check(self, item: RegionalAccessRequestEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAccessRequestEntryValidator:
    """Runs every rule of a regional access request entry."""

    rules: list[RegionalAccessRequestEntryRule]

    def validate(self, item: RegionalAccessRequestEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalAccessRequestEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAccessRequestEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_access_request_entry_validator() -> RegionalAccessRequestEntryValidator:
    return RegionalAccessRequestEntryValidator(
        rules=[RegionalAccessRequestEntryRequiredTitleRule(message="regional access request entry needs a value"), RegionalAccessRequestEntryCodePrefixRule(prefix="X"), RegionalAccessRequestEntryTitleLengthRule(max_length=80)],
    )


class RegionalAccessRequestEntryStore(Protocol):
    """Keeps regional access request entries by code."""

    def find(self, code: str) -> RegionalAccessRequestEntry | None: ...

    def save(self, item: RegionalAccessRequestEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAccessRequestEntry]: ...


@dataclass
class MemoryRegionalAccessRequestEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAccessRequestEntry]
    order: list[str]

    def find(self, code: str) -> RegionalAccessRequestEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAccessRequestEntry) -> None:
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

    def list(self) -> list[RegionalAccessRequestEntry]:
        out: list[RegionalAccessRequestEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_access_request_entry_store() -> RegionalAccessRequestEntryStore:
    return MemoryRegionalAccessRequestEntryStore(items={}, order=[])


@dataclass
class CachedRegionalAccessRequestEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAccessRequestEntryStore
    entries: dict[str, RegionalAccessRequestEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAccessRequestEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAccessRequestEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAccessRequestEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAccessRequestEntry]:
        return self.inner.list()


def new_cached_regional_access_request_entry_store(
    inner: MemoryRegionalAccessRequestEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalAccessRequestEntryStore:
    return CachedRegionalAccessRequestEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAccessRequestEntryQuery:
    """Selects regional access request entries. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAccessRequestEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAccessRequestEntry]) -> list[RegionalAccessRequestEntry]:
        matched: list[RegionalAccessRequestEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_access_request_entries(
    store: RegionalAccessRequestEntryStore,
    query: RegionalAccessRequestEntryQuery,
) -> list[RegionalAccessRequestEntry]:
    return query.apply(store.list())


class RegionalAccessRequestEntryStep(Protocol):
    """One step of the regional access request entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float: ...


@dataclass
class PercentRegionalAccessRequestEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalAccessRequestEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentRegionalAccessRequestEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalAccessRequestEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalAccessRequestEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAccessRequestEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalAccessRequestEntryEngine:
    """Runs the regional access request entry steps in order and keeps a trace of each."""

    steps: list[RegionalAccessRequestEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalAccessRequestEntry) -> float:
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

    def evaluate_all(self, items: list[RegionalAccessRequestEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_access_request_entry_engine(flags: Registry) -> RegionalAccessRequestEntryEngine:
    return RegionalAccessRequestEntryEngine(
        steps=[PercentRegionalAccessRequestEntryAdjuster(percent=-9.2), FlaggedRegionalAccessRequestEntryAdjuster(flags=flags, flag="regional-access-request-entry-default", percent=3.6), SegmentRegionalAccessRequestEntryAdjuster(factors={"west": 1.37}), MinimumRegionalAccessRequestEntryAdjuster(minimum=12.0), TieredRegionalAccessRequestEntryAdjuster(bounds=[1723.0, 2277.0, 3834.0, 5318.0], rates=[0.91, 1.01, 1.12, 1.18])],
        trace=[],
        floor=4.4,
        ceiling=79885.9,
    )


@dataclass
class RegionalAccessRequestEntryView:
    """How screens and exports show a regional access request entry."""

    code: str
    title: str
    duration_minutes_text: str
    label: str
    schema_version: str
    ceiling: str
    timezone: str
    summary: str
    margin: str
    segment: str
    floor_value_text: str
    status_label: str


def to_regional_access_request_entry_view(item: RegionalAccessRequestEntry) -> RegionalAccessRequestEntryView:
    return RegionalAccessRequestEntryView(
        code=item.code,
        title=item.title,
        duration_minutes_text=str(item.duration_minutes),
        label=truncate(item.label, 120),
        schema_version=str(item.schema_version),
        ceiling=format(item.ceiling, ".2f"),
        timezone=truncate(item.timezone, 64),
        summary=item.summary,
        margin=format(item.margin, ".2f"),
        segment=item.segment,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_access_request_entry_views(
    items: list[RegionalAccessRequestEntry],
) -> list[RegionalAccessRequestEntryView]:
    views: list[RegionalAccessRequestEntryView] = []
    for item in items:
        views.append(to_regional_access_request_entry_view(item))
    return views


def sum_regional_access_request_entry_view(view: RegionalAccessRequestEntryView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_schema_version = int(view.schema_version)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + float(parsed_schema_version) + parsed_ceiling


@dataclass
class RegionalAccessRequestEntryService:
    """Moves regional access request entries through their life cycle and keeps a journal of what it did."""

    store: RegionalAccessRequestEntryStore
    validator: RegionalAccessRequestEntryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalAccessRequestEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional access request entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalAccessRequestEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional access request entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalAccessRequestEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional access request entry {code} not found")
        result = self.engine.price(item)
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


def new_regional_access_request_entry_service(
    store: RegionalAccessRequestEntryStore,
    clock: Clock,
    flags: Registry,
) -> RegionalAccessRequestEntryService:
    return RegionalAccessRequestEntryService(
        store=store,
        validator=default_regional_access_request_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_access_request_entry_engine(flags),
    )


def regional_access_request_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_regional_access_request_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_access_request_variances_for_entry(
    items: list[ManualAccessRequestVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_regional_access_request_entries_from_variance(
    items: list[ManualAccessRequestVariance],
) -> list[RegionalAccessRequestEntry]:
    out: list[RegionalAccessRequestEntry] = []
    for item in items:
        derived = new_regional_access_request_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_regional_access_request_entry(item: RegionalAccessRequestEntry) -> float:
    return manual_access_request_variance_weight(9, True)


def summarize_seasonal_masking_rule_allocations_for_entry(
    items: list[SeasonalMaskingRuleAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_access_request_entries_from_allocation(
    items: list[SeasonalMaskingRuleAllocation],
) -> list[RegionalAccessRequestEntry]:
    out: list[RegionalAccessRequestEntry] = []
    for item in items:
        derived = new_regional_access_request_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_regional_access_request_entry(item: RegionalAccessRequestEntry) -> str:
    return classify_rolling_masking_rule_ledger(item.net_value())
