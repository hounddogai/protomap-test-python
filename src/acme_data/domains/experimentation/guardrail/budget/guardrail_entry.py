"""Guardrail entries: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.proposal.exposure_plan import exposure_plan_weight
from acme_data.domains.experimentation.exposure.proposal.exposure_threshold import ExposureThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailEntryStatus(StrEnum):
    """Where a guardrail entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailEntry:
    """A guardrail entry as the guardrail team keeps it."""

    code: str
    name: str
    archived: bool
    ends_at: int
    external_ref: str
    freshness_hours: int
    status: GuardrailEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailEntryStatus) -> bool:
        match self.status:
            case GuardrailEntryStatus.OPEN:
                return next_ == GuardrailEntryStatus.RESOLVED
            case GuardrailEntryStatus.IN_REVIEW:
                match next_:
                    case GuardrailEntryStatus.REOPENED:
                        return True
                return False
            case GuardrailEntryStatus.RESOLVED:
                return next_ == GuardrailEntryStatus.ARCHIVED
            case GuardrailEntryStatus.REOPENED:
                return next_ == GuardrailEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: GuardrailEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'guardrail entry'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.ends_at), 2)

    def copy(self) -> GuardrailEntry:
        return GuardrailEntry(
            code=self.code,
            name=self.name,
            archived=self.archived,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_entry(code: str, name: str) -> GuardrailEntry:
    """Starts a guardrail entry in status open."""
    return GuardrailEntry(
        code=code,
        name=name,
        archived=False,
        ends_at=0,
        external_ref="",
        freshness_hours=0,
        status=GuardrailEntryStatus.OPEN,
    )


class GuardrailEntryRule(Protocol):
    """A rule a guardrail entry must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailEntry) -> list[str]: ...


@dataclass
class GuardrailEntryCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailEntryAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: GuardrailEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is duplicated"]
        return []


@dataclass
class GuardrailEntryRequiredCodeRule:
    message: str

    def check(self, item: GuardrailEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailEntryValidator:
    """Runs every rule of a guardrail entry."""

    rules: list[GuardrailEntryRule]

    def validate(self, item: GuardrailEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_entry_validator() -> GuardrailEntryValidator:
    return GuardrailEntryValidator(
        rules=[GuardrailEntryCodePrefixRule(prefix="ACM"), GuardrailEntryAllowedExternalRefRule(allowed=["batched"]), GuardrailEntryRequiredCodeRule(message="guardrail entry needs this field")],
    )


class GuardrailEntryStore(Protocol):
    """Keeps guardrail entries by code."""

    def find(self, code: str) -> GuardrailEntry | None: ...

    def save(self, item: GuardrailEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailEntry]: ...


@dataclass
class MemoryGuardrailEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailEntry]
    order: list[str]

    def find(self, code: str) -> GuardrailEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailEntry) -> None:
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

    def list(self) -> list[GuardrailEntry]:
        out: list[GuardrailEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_entry_store() -> GuardrailEntryStore:
    return MemoryGuardrailEntryStore(items={}, order=[])


@dataclass
class CachedGuardrailEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailEntryStore
    entries: dict[str, GuardrailEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailEntry]:
        return self.inner.list()


def new_cached_guardrail_entry_store(
    inner: MemoryGuardrailEntryStore,
    ttl: int,
    clock: Clock,
) -> GuardrailEntryStore:
    return CachedGuardrailEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailEntryQuery:
    """Selects guardrail entries. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailEntry]) -> list[GuardrailEntry]:
        matched: list[GuardrailEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_entries(store: GuardrailEntryStore, query: GuardrailEntryQuery) -> list[GuardrailEntry]:
    return query.apply(store.list())


class GuardrailEntryStep(Protocol):
    """One step of the guardrail entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailEntry, value: float) -> float: ...


@dataclass
class GuardrailEntryEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingGuardrailEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGuardrailEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGuardrailEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGuardrailEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGuardrailEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GuardrailEntryEngine:
    """Runs the guardrail entry steps in order and keeps a trace of each."""

    steps: list[GuardrailEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailEntry) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[GuardrailEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_entry_engine(flags: Registry) -> GuardrailEntryEngine:
    return GuardrailEntryEngine(
        steps=[GuardrailEntryEndsAtOffsetAdjuster(weight=0.53), RoundingGuardrailEntryAdjuster(step=0.5), PercentGuardrailEntryAdjuster(percent=-12.1), FlaggedGuardrailEntryAdjuster(flags=flags, flag="guardrail-entry-primary", percent=3.8), MinimumGuardrailEntryAdjuster(minimum=38.6), TieredGuardrailEntryAdjuster(bounds=[2620.0, 6016.0], rates=[1.15, 1.0])],
        trace=[],
        floor=0.7,
        ceiling=51726.5,
    )


@dataclass
class GuardrailEntryReport:
    """Totals of guardrail entries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_guardrail_entry_report(title: str, items: list[GuardrailEntry], clock: Clock) -> GuardrailEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37418.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37418.0:
            break
        spent += amount
        accepted += 1
    return accepted


def guardrail_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_guardrail_entry_code(code: str) -> str:
    """Puts a guardrail entry code in its canonical GE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GE-"):
        return clean
    return f"GE-{clean.replace(' ', '-')}"


def classify_guardrail_entry(score: float) -> str:
    """Names the band a guardrail entry score falls in."""
    if score < 39.4:
        return "medium"
    if score < 83.4:
        return "elevated"
    if score < 93.3:
        return "watch"
    if score < 96.4:
        return "minimal"
    return "low"


def summarize_exposure_thresholds_for_entry(items: list[ExposureThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_guardrail_entries_from_threshold(items: list[ExposureThreshold]) -> list[GuardrailEntry]:
    out: list[GuardrailEntry] = []
    for item in items:
        derived = new_guardrail_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_guardrail_entry(item: GuardrailEntry) -> float:
    return exposure_plan_weight(7, True)
