"""Consent entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.threshold.masking_rule_threshold import (
    MaskingRuleThreshold,
    normalize_masking_rule_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentEntryStatus(StrEnum):
    """Where a consent entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentEntry:
    """The record of a consent entry and its current status."""

    code: str
    title: str
    dataset_id: str
    watermark: int
    rate: float
    duration_minutes: int
    status: ConsentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentEntryStatus) -> bool:
        match self.status:
            case ConsentEntryStatus.PROPOSED:
                match next_:
                    case ConsentEntryStatus.REJECTED | ConsentEntryStatus.WITHDRAWN:
                        return True
                return False
            case ConsentEntryStatus.APPROVED:
                return next_ == ConsentEntryStatus.REJECTED or next_ == ConsentEntryStatus.WITHDRAWN
            case ConsentEntryStatus.REJECTED:
                match next_:
                    case ConsentEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent entry'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.rate + float(self.watermark), 2)

    def copy(self) -> ConsentEntry:
        return ConsentEntry(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consent_entry(code: str, title: str) -> ConsentEntry:
    """Starts a consent entry in status proposed."""
    return ConsentEntry(
        code=code,
        title=title,
        dataset_id="",
        watermark=0,
        rate=0.0,
        duration_minutes=0,
        status=ConsentEntryStatus.PROPOSED,
    )


class ConsentEntryRule(Protocol):
    """A rule a consent entry must pass. Check returns its problems, or none."""

    def check(self, item: ConsentEntry) -> list[str]: ...


@dataclass
class ConsentEntryDatasetIdLengthRule:
    max_length: int

    def check(self, item: ConsentEntry) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentEntryCodePrefixRule:
    prefix: str

    def check(self, item: ConsentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsentEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class ConsentEntryCodeLengthRule:
    max_length: int

    def check(self, item: ConsentEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentEntryRequiredTitleRule:
    message: str

    def check(self, item: ConsentEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentEntryValidator:
    """Runs every rule of a consent entry."""

    rules: list[ConsentEntryRule]

    def validate(self, item: ConsentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_entry_validator() -> ConsentEntryValidator:
    return ConsentEntryValidator(
        rules=[ConsentEntryDatasetIdLengthRule(max_length=3600), ConsentEntryCodePrefixRule(prefix="OPS"), ConsentEntryAllowedCodeRule(allowed=[]), ConsentEntryCodeLengthRule(max_length=16), ConsentEntryRequiredTitleRule(message="consent entry needs a value")],
    )


class ConsentEntryStore(Protocol):
    """Keeps consent entries by code."""

    def find(self, code: str) -> ConsentEntry | None: ...

    def save(self, item: ConsentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentEntry]: ...


@dataclass
class MemoryConsentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentEntry]
    order: list[str]

    def find(self, code: str) -> ConsentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentEntry) -> None:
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

    def list(self) -> list[ConsentEntry]:
        out: list[ConsentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_entry_store() -> ConsentEntryStore:
    return MemoryConsentEntryStore(items={}, order=[])


@dataclass
class CachedConsentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentEntryStore
    entries: dict[str, ConsentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentEntry]:
        return self.inner.list()


def new_cached_consent_entry_store(inner: MemoryConsentEntryStore, ttl: int, clock: Clock) -> ConsentEntryStore:
    return CachedConsentEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentEntryQuery:
    """Selects consent entries. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentEntry]) -> list[ConsentEntry]:
        matched: list[ConsentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_entries(store: ConsentEntryStore, query: ConsentEntryQuery) -> list[ConsentEntry]:
    return query.apply(store.list())


class ConsentEntryFactor(Protocol):
    """One step of the consent entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentEntry, value: float) -> float: ...


@dataclass
class RoundingConsentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentEntryEngine:
    """Runs the consent entry steps in order and keeps a trace of each."""

    steps: list[ConsentEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentEntry) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_entry_engine(flags: Registry) -> ConsentEntryEngine:
    return ConsentEntryEngine(
        steps=[RoundingConsentEntryAdjuster(step=0.1), FlaggedConsentEntryAdjuster(flags=flags, flag="consent-entry-adaptive", percent=-8.0), TieredConsentEntryAdjuster(bounds=[1462.0, 2256.0, 7727.0, 9304.0], rates=[1.16, 0.99, 0.81, 0.8])],
        trace=[],
        floor=1.9,
        ceiling=32832.9,
    )


@dataclass
class ConsentEntryView:
    """How screens and exports show a consent entry."""

    code: str
    title: str
    dataset_id_text: str
    watermark: str
    rate: str
    duration_minutes_text: str
    status_label: str


def to_consent_entry_view(item: ConsentEntry) -> ConsentEntryView:
    return ConsentEntryView(
        code=item.code,
        title=truncate(item.title, 64),
        dataset_id_text=item.dataset_id,
        watermark=str(item.watermark),
        rate=format(item.rate, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_consent_entry_views(items: list[ConsentEntry]) -> list[ConsentEntryView]:
    views: list[ConsentEntryView] = []
    for item in items:
        views.append(to_consent_entry_view(item))
    return views


def sum_consent_entry_view(view: ConsentEntryView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_watermark) + parsed_rate + float(parsed_duration_minutes)


@dataclass
class ConsentEntryReport:
    """Totals of consent entries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consent_entry_report(title: str, items: list[ConsentEntry], clock: Clock) -> ConsentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentEntryCoordinator:
    """Moves consent entries through their life cycle and keeps a journal of what it did."""

    store: ConsentEntryStore
    validator: ConsentEntryValidator
    clock: Clock
    journal: list[str]
    engine: ConsentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent entry {code} not found")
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


def new_consent_entry_coordinator(
    store: ConsentEntryStore,
    clock: Clock,
    flags: Registry,
) -> ConsentEntryCoordinator:
    return ConsentEntryCoordinator(
        store=store,
        validator=default_consent_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_entry_engine(flags),
    )


def consent_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def consent_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43218.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43218.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_masking_rule_thresholds_for_entry(items: list[MaskingRuleThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_consent_entries_from_threshold(items: list[MaskingRuleThreshold]) -> list[ConsentEntry]:
    out: list[ConsentEntry] = []
    for item in items:
        derived = new_consent_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_consent_entry(item: ConsentEntry) -> str:
    return normalize_masking_rule_threshold_code(item.code)
