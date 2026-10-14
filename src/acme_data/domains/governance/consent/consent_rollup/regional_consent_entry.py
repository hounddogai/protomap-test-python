"""Regional consent entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rollup.access_request_profile import AccessRequestProfile
from acme_data.domains.governance.access_request.rollup.lenient_access_request_window import (
    lenient_access_request_window_bucket,
)
from acme_data.domains.governance.consent.weighted_consent_budget.regional_consent_budget import (
    RegionalConsentBudget,
    normalize_regional_consent_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConsentEntryStatus(StrEnum):
    """Where a regional consent entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalConsentEntry:
    """One regional consent entry, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    quantity: int
    notes: str
    ends_at: int
    status: RegionalConsentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentEntryStatus) -> bool:
        match self.status:
            case RegionalConsentEntryStatus.CREATED:
                match next_:
                    case RegionalConsentEntryStatus.VALIDATED | RegionalConsentEntryStatus.PUBLISHED:
                        return True
                return False
            case RegionalConsentEntryStatus.VALIDATED:
                match next_:
                    case RegionalConsentEntryStatus.RETIRED:
                        return True
                return False
            case RegionalConsentEntryStatus.PUBLISHED:
                return next_ == RegionalConsentEntryStatus.RETIRED
        return False

    def move_to(self, next_: RegionalConsentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) * float(self.quantity), 2)

    def copy(self) -> RegionalConsentEntry:
        return RegionalConsentEntry(
            code=self.code,
            title=self.title,
            region=self.region,
            quantity=self.quantity,
            notes=self.notes,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_consent_entry(code: str, title: str) -> RegionalConsentEntry:
    """Starts a regional consent entry in status created."""
    return RegionalConsentEntry(
        code=code,
        title=title,
        region="",
        quantity=0,
        notes="",
        ends_at=0,
        status=RegionalConsentEntryStatus.CREATED,
    )


class RegionalConsentEntryRule(Protocol):
    """A rule a regional consent entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentEntry) -> list[str]: ...


@dataclass
class RegionalConsentEntryRegionLengthRule:
    max_length: int

    def check(self, item: RegionalConsentEntry) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentEntryNotesLengthRule:
    max_length: int

    def check(self, item: RegionalConsentEntry) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentEntryRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsentEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentEntryValidator:
    """Runs every rule of a regional consent entry."""

    rules: list[RegionalConsentEntryRule]

    def validate(self, item: RegionalConsentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_entry_validator() -> RegionalConsentEntryValidator:
    return RegionalConsentEntryValidator(
        rules=[RegionalConsentEntryRegionLengthRule(max_length=32), RegionalConsentEntryNotesLengthRule(max_length=1000), RegionalConsentEntryRequiredCodeRule(message="regional consent entry needs a value")],
    )


class RegionalConsentEntryStore(Protocol):
    """Keeps regional consent entries by code."""

    def find(self, code: str) -> RegionalConsentEntry | None: ...

    def save(self, item: RegionalConsentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentEntry]: ...


@dataclass
class MemoryRegionalConsentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentEntry]
    order: list[str]

    def find(self, code: str) -> RegionalConsentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentEntry) -> None:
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

    def list(self) -> list[RegionalConsentEntry]:
        out: list[RegionalConsentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_entry_store() -> RegionalConsentEntryStore:
    return MemoryRegionalConsentEntryStore(items={}, order=[])


@dataclass
class CachedRegionalConsentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentEntryStore
    entries: dict[str, RegionalConsentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentEntry]:
        return self.inner.list()


def new_cached_regional_consent_entry_store(
    inner: MemoryRegionalConsentEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentEntryStore:
    return CachedRegionalConsentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentEntryQuery:
    """Selects regional consent entries. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentEntry]) -> list[RegionalConsentEntry]:
        matched: list[RegionalConsentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_entries(
    store: RegionalConsentEntryStore,
    query: RegionalConsentEntryQuery,
) -> list[RegionalConsentEntry]:
    return query.apply(store.list())


class RegionalConsentEntryFactor(Protocol):
    """One step of the regional consent entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentEntry, value: float) -> float: ...


@dataclass
class CapRegionalConsentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConsentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalConsentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalConsentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalConsentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalConsentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionRegionalConsentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RegionalConsentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalConsentEntryEngine:
    """Runs the regional consent entry steps in order and keeps a trace of each."""

    steps: list[RegionalConsentEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalConsentEntry) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_consent_entry_engine(flags: Registry) -> RegionalConsentEntryEngine:
    return RegionalConsentEntryEngine(
        steps=[CapRegionalConsentEntryAdjuster(cap=14340.0), FlaggedRegionalConsentEntryAdjuster(flags=flags, flag="regional-consent-entry-rolling", percent=3.3), RoundingRegionalConsentEntryAdjuster(step=0.05), MinimumRegionalConsentEntryAdjuster(minimum=40.6), RegionRegionalConsentEntryAdjuster(factors={"south": 1.35})],
        trace=[],
        floor=2.0,
        ceiling=48699.2,
    )


@dataclass
class RegionalConsentEntryView:
    """How screens and exports show a regional consent entry."""

    code: str
    title: str
    region_text: str
    quantity: str
    notes: str
    ends_at_text: str
    status_label: str


def to_regional_consent_entry_view(item: RegionalConsentEntry) -> RegionalConsentEntryView:
    return RegionalConsentEntryView(
        code=item.code,
        title=item.title,
        region_text=item.region,
        quantity=str(item.quantity),
        notes=item.notes,
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_consent_entry_views(items: list[RegionalConsentEntry]) -> list[RegionalConsentEntryView]:
    views: list[RegionalConsentEntryView] = []
    for item in items:
        views.append(to_regional_consent_entry_view(item))
    return views


def sum_regional_consent_entry_view(view: RegionalConsentEntryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_quantity) + float(parsed_ends_at)


@dataclass
class RegionalConsentEntryReport:
    """Totals of regional consent entries by region."""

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


def build_regional_consent_entry_report(
    title: str,
    items: list[RegionalConsentEntry],
    clock: Clock,
) -> RegionalConsentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConsentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConsentEntryWorkflow:
    """Moves regional consent entries through their life cycle and keeps a journal of what it did."""

    store: RegionalConsentEntryStore
    validator: RegionalConsentEntryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConsentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsentEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsentEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_consent_entry_workflow(
    store: RegionalConsentEntryStore,
    clock: Clock,
    flags: Registry,
) -> RegionalConsentEntryWorkflow:
    return RegionalConsentEntryWorkflow(
        store=store,
        validator=default_regional_consent_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_consent_entry_engine(flags),
    )


def merge_regional_consent_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_consent_entry(score: float) -> str:
    """Names the band a regional consent entry score falls in."""
    if score < 13.0:
        return "high"
    if score < 52.5:
        return "ok"
    if score < 64.9:
        return "elevated"
    return "minimal"


def probe_regional_consent_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-consent-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_consent_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_consent_budgets_for_entry(items: list[RegionalConsentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_consent_entries_from_budget(items: list[RegionalConsentBudget]) -> list[RegionalConsentEntry]:
    out: list[RegionalConsentEntry] = []
    for item in items:
        derived = new_regional_consent_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_regional_consent_entry(item: RegionalConsentEntry) -> str:
    return normalize_regional_consent_budget_code(item.code)


def summarize_access_request_profiles_for_entry(items: list[AccessRequestProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_consent_entries_from_profile(items: list[AccessRequestProfile]) -> list[RegionalConsentEntry]:
    out: list[RegionalConsentEntry] = []
    for item in items:
        derived = new_regional_consent_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_regional_consent_entry(item: RegionalConsentEntry) -> str:
    return lenient_access_request_window_bucket(item.weighted_load())
