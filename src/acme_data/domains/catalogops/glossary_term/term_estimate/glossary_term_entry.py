"""Glossary term entries: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.cycle.domain_budget import normalize_domain_budget_code
from acme_data.domains.catalogops.domain.cycle.pending_domain_window import PendingDomainWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermEntryStatus(StrEnum):
    """Where a glossary term entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermEntry:
    """A glossary term entry as the glossary term team keeps it."""

    code: str
    name: str
    attempts: int
    timezone: str
    minimum: float
    region: str
    segment: str
    feature_name: str
    status: GlossaryTermEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermEntryStatus) -> bool:
        match self.status:
            case GlossaryTermEntryStatus.OPEN:
                match next_:
                    case GlossaryTermEntryStatus.RESOLVED | GlossaryTermEntryStatus.REOPENED:
                        return True
                return False
            case GlossaryTermEntryStatus.IN_REVIEW:
                match next_:
                    case GlossaryTermEntryStatus.RESOLVED | GlossaryTermEntryStatus.REOPENED:
                        return True
                return False
            case GlossaryTermEntryStatus.RESOLVED:
                return next_ == GlossaryTermEntryStatus.REOPENED or next_ == GlossaryTermEntryStatus.ARCHIVED
            case GlossaryTermEntryStatus.REOPENED:
                match next_:
                    case GlossaryTermEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term entry'} {self.code}"

    def projected_load(self) -> float:
        return round(self.minimum - float(self.attempts), 2)

    def copy(self) -> GlossaryTermEntry:
        return GlossaryTermEntry(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            timezone=self.timezone,
            minimum=self.minimum,
            region=self.region,
            segment=self.segment,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_entry(code: str, name: str) -> GlossaryTermEntry:
    """Starts a glossary term entry in status open."""
    return GlossaryTermEntry(
        code=code,
        name=name,
        attempts=0,
        timezone="",
        minimum=0.0,
        region="",
        segment="",
        feature_name="",
        status=GlossaryTermEntryStatus.OPEN,
    )


class GlossaryTermEntryRule(Protocol):
    """A rule a glossary term entry must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermEntry) -> list[str]: ...


@dataclass
class GlossaryTermEntryAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: GlossaryTermEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is stale"]
        return []


@dataclass
class GlossaryTermEntryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermEntry) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermEntryTimezoneLengthRule:
    max_length: int

    def check(self, item: GlossaryTermEntry) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermEntryValidator:
    """Runs every rule of a glossary term entry."""

    rules: list[GlossaryTermEntryRule]

    def validate(self, item: GlossaryTermEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_entry_validator() -> GlossaryTermEntryValidator:
    return GlossaryTermEntryValidator(
        rules=[GlossaryTermEntryAllowedTimezoneRule(allowed=["weighted", "seasonal"]), GlossaryTermEntryMinimumRangeRule(min=4.8, max=2731.9), GlossaryTermEntryTimezoneLengthRule(max_length=120)],
    )


class GlossaryTermEntryStore(Protocol):
    """Keeps glossary term entries by code."""

    def find(self, code: str) -> GlossaryTermEntry | None: ...

    def save(self, item: GlossaryTermEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermEntry]: ...


@dataclass
class MemoryGlossaryTermEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermEntry]
    order: list[str]

    def find(self, code: str) -> GlossaryTermEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermEntry) -> None:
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

    def list(self) -> list[GlossaryTermEntry]:
        out: list[GlossaryTermEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_entry_store() -> GlossaryTermEntryStore:
    return MemoryGlossaryTermEntryStore(items={}, order=[])


@dataclass
class CachedGlossaryTermEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermEntryStore
    entries: dict[str, GlossaryTermEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermEntry]:
        return self.inner.list()


def new_cached_glossary_term_entry_store(
    inner: MemoryGlossaryTermEntryStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermEntryStore:
    return CachedGlossaryTermEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermEntryQuery:
    """Selects glossary term entries. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermEntry]) -> list[GlossaryTermEntry]:
        matched: list[GlossaryTermEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_entries(
    store: GlossaryTermEntryStore,
    query: GlossaryTermEntryQuery,
) -> list[GlossaryTermEntry]:
    return query.apply(store.list())


class GlossaryTermEntryFactor(Protocol):
    """One step of the glossary term entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermEntry, value: float) -> float: ...


@dataclass
class PercentGlossaryTermEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionGlossaryTermEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlossaryTermEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlossaryTermEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermEntryEngine:
    """Runs the glossary term entry steps in order and keeps a trace of each."""

    steps: list[GlossaryTermEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermEntry) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_entry_engine() -> GlossaryTermEntryEngine:
    return GlossaryTermEntryEngine(
        steps=[PercentGlossaryTermEntryAdjuster(percent=22.0), RegionGlossaryTermEntryAdjuster(factors={"north": 0.93, "east": 1.17, "west": 1.02}), MinimumGlossaryTermEntryAdjuster(minimum=27.8)],
        trace=[],
        floor=4.1,
        ceiling=93773.9,
    )


@dataclass
class GlossaryTermEntryView:
    """How screens and exports show a glossary term entry."""

    code: str
    name: str
    attempts: str
    timezone: str
    minimum: str
    region: str
    segment: str
    feature_name: str
    status_label: str


def to_glossary_term_entry_view(item: GlossaryTermEntry) -> GlossaryTermEntryView:
    return GlossaryTermEntryView(
        code=truncate(item.code, 64),
        name=item.name,
        attempts=str(item.attempts),
        timezone=item.timezone,
        minimum=format(item.minimum, ".2f"),
        region=truncate(item.region, 80),
        segment=item.segment,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_entry_views(items: list[GlossaryTermEntry]) -> list[GlossaryTermEntryView]:
    views: list[GlossaryTermEntryView] = []
    for item in items:
        views.append(to_glossary_term_entry_view(item))
    return views


def sum_glossary_term_entry_view(view: GlossaryTermEntryView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_minimum = float(view.minimum)
    return float(parsed_attempts) + parsed_minimum


@dataclass
class GlossaryTermEntryReport:
    """Totals of glossary term entries by region."""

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


def build_glossary_term_entry_report(
    title: str,
    items: list[GlossaryTermEntry],
    clock: Clock,
) -> GlossaryTermEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_glossary_term_entry_code(code: str) -> str:
    """Puts a glossary term entry code in its canonical GTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTE-"):
        return clean
    return f"GTE-{clean.replace(' ', '-')}"


def glossary_term_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66551.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66551.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_domain_windows_for_entry(items: list[PendingDomainWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_glossary_term_entries_from_window(items: list[PendingDomainWindow]) -> list[GlossaryTermEntry]:
    out: list[GlossaryTermEntry] = []
    for item in items:
        derived = new_glossary_term_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_glossary_term_entry(item: GlossaryTermEntry) -> str:
    return normalize_domain_budget_code(item.code)
