"""Default domain summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.entry.manual_glossary_term_entry import (
    ManualGlossaryTermEntry,
    normalize_manual_glossary_term_entry_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultDomainSummaryStatus(StrEnum):
    """Where a default domain summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultDomainSummary:
    """One default domain summary, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    sample_rate: float
    capacity: int
    archived: bool
    description: str
    updated_at: int
    status: DefaultDomainSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDomainSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDomainSummaryStatus) -> bool:
        match self.status:
            case DefaultDomainSummaryStatus.REQUESTED:
                return next_ == DefaultDomainSummaryStatus.GRANTED
            case DefaultDomainSummaryStatus.GRANTED:
                match next_:
                    case DefaultDomainSummaryStatus.REVOKED | DefaultDomainSummaryStatus.EXPIRED:
                        return True
                return False
            case DefaultDomainSummaryStatus.REVOKED:
                match next_:
                    case DefaultDomainSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDomainSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default domain summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'default domain summary'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.sample_rate - float(self.updated_at), 2)

    def copy(self) -> DefaultDomainSummary:
        return DefaultDomainSummary(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            archived=self.archived,
            description=self.description,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_domain_summary(code: str, name: str) -> DefaultDomainSummary:
    """Starts a default domain summary in status requested."""
    return DefaultDomainSummary(
        code=code,
        name=name,
        checksum="",
        sample_rate=0.0,
        capacity=0,
        archived=False,
        description="",
        updated_at=0,
        status=DefaultDomainSummaryStatus.REQUESTED,
    )


class DefaultDomainSummaryRule(Protocol):
    """A rule a default domain summary must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDomainSummary) -> list[str]: ...


@dataclass
class DefaultDomainSummaryRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultDomainSummary) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDomainSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainSummaryCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDomainSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDomainSummaryRequiredChecksumRule:
    message: str

    def check(self, item: DefaultDomainSummary) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDomainSummary) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDomainSummaryValidator:
    """Runs every rule of a default domain summary."""

    rules: list[DefaultDomainSummaryRule]

    def validate(self, item: DefaultDomainSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDomainSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDomainSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_domain_summary_validator() -> DefaultDomainSummaryValidator:
    return DefaultDomainSummaryValidator(
        rules=[DefaultDomainSummaryRequiredDescriptionRule(message="default domain summary needs an entry"), DefaultDomainSummaryCodeLengthRule(max_length=16), DefaultDomainSummaryCodePrefixRule(prefix="ACM"), DefaultDomainSummaryRequiredChecksumRule(message="default domain summary needs a value"), DefaultDomainSummaryUpdatedAtRangeRule(min=64, max=86400)],
    )


class DefaultDomainSummaryStore(Protocol):
    """Keeps default domain summaries by code."""

    def find(self, code: str) -> DefaultDomainSummary | None: ...

    def save(self, item: DefaultDomainSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDomainSummary]: ...


@dataclass
class MemoryDefaultDomainSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDomainSummary]
    order: list[str]

    def find(self, code: str) -> DefaultDomainSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDomainSummary) -> None:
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

    def list(self) -> list[DefaultDomainSummary]:
        out: list[DefaultDomainSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_domain_summary_store() -> DefaultDomainSummaryStore:
    return MemoryDefaultDomainSummaryStore(items={}, order=[])


@dataclass
class CachedDefaultDomainSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDomainSummaryStore
    entries: dict[str, DefaultDomainSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDomainSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDomainSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDomainSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDomainSummary]:
        return self.inner.list()


def new_cached_default_domain_summary_store(
    inner: MemoryDefaultDomainSummaryStore,
    ttl: int,
    clock: Clock,
) -> DefaultDomainSummaryStore:
    return CachedDefaultDomainSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDomainSummaryQuery:
    """Selects default domain summaries. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDomainSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDomainSummary]) -> list[DefaultDomainSummary]:
        matched: list[DefaultDomainSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_domain_summaries(
    store: DefaultDomainSummaryStore,
    query: DefaultDomainSummaryQuery,
) -> list[DefaultDomainSummary]:
    return query.apply(store.list())


class DefaultDomainSummaryStep(Protocol):
    """One step of the default domain summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDomainSummary, value: float) -> float: ...


@dataclass
class RoundingDefaultDomainSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDefaultDomainSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultDomainSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultDomainSummarySampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedDefaultDomainSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultDomainSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDomainSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultDomainSummaryEngine:
    """Runs the default domain summary steps in order and keeps a trace of each."""

    steps: list[DefaultDomainSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultDomainSummary) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultDomainSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_domain_summary_engine(flags: Registry) -> DefaultDomainSummaryEngine:
    return DefaultDomainSummaryEngine(
        steps=[RoundingDefaultDomainSummaryAdjuster(step=0.05), NameDefaultDomainSummaryAdjuster(factors={"retail": 0.95, "west": 1.1, "central": 1.39}), CapDefaultDomainSummaryAdjuster(cap=43153.0), DefaultDomainSummarySampleRateOffsetAdjuster(weight=1.82), FlaggedDefaultDomainSummaryAdjuster(flags=flags, flag="default-domain-summary-strict", percent=-0.1), TieredDefaultDomainSummaryAdjuster(bounds=[692.0, 2737.0, 4294.0, 7378.0], rates=[0.98, 0.83, 1.09, 0.87])],
        trace=[],
        floor=2.4,
        ceiling=97014.0,
    )


@dataclass
class DefaultDomainSummaryView:
    """How screens and exports show a default domain summary."""

    code_text: str
    name_text: str
    checksum: str
    sample_rate: str
    capacity: str
    archived: str
    description_text: str
    updated_at: str
    status_label: str


def to_default_domain_summary_view(item: DefaultDomainSummary) -> DefaultDomainSummaryView:
    return DefaultDomainSummaryView(
        code_text=truncate(item.code, 64),
        name_text=truncate(item.name, 64),
        checksum=truncate(item.checksum, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        capacity=str(item.capacity),
        archived=f"{item.archived}",
        description_text=item.description,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_domain_summary_views(items: list[DefaultDomainSummary]) -> list[DefaultDomainSummaryView]:
    views: list[DefaultDomainSummaryView] = []
    for item in items:
        views.append(to_default_domain_summary_view(item))
    return views


def sum_default_domain_summary_view(view: DefaultDomainSummaryView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_capacity = int(view.capacity)
    parsed_updated_at = int(view.updated_at)
    return parsed_sample_rate + float(parsed_capacity) + float(parsed_updated_at)


@dataclass
class DefaultDomainSummaryReport:
    """Totals of default domain summaries by name."""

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


def build_default_domain_summary_report(
    title: str,
    items: list[DefaultDomainSummary],
    clock: Clock,
) -> DefaultDomainSummaryReport:
    groups: dict[str, list[DefaultDomainSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDomainSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return DefaultDomainSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultDomainSummaryService:
    """Moves default domain summaries through their life cycle and keeps a journal of what it did."""

    store: DefaultDomainSummaryStore
    validator: DefaultDomainSummaryValidator
    clock: Clock
    journal: list[str]
    engine: DefaultDomainSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDomainSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDomainSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default domain summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_default_domain_summary_service(
    store: DefaultDomainSummaryStore,
    clock: Clock,
    flags: Registry,
) -> DefaultDomainSummaryService:
    return DefaultDomainSummaryService(
        store=store,
        validator=default_default_domain_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_default_domain_summary_engine(flags),
    )


def normalize_default_domain_summary_code(code: str) -> str:
    """Puts a default domain summary code in its canonical DDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDS-"):
        return clean
    return f"DDS-{clean.replace(' ', '-')}"


def default_domain_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88211.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88211.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_glossary_term_entries_for_summary(items: list[ManualGlossaryTermEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_default_domain_summaries_from_entry(items: list[ManualGlossaryTermEntry]) -> list[DefaultDomainSummary]:
    out: list[DefaultDomainSummary] = []
    for item in items:
        derived = new_default_domain_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_default_domain_summary(item: DefaultDomainSummary) -> str:
    return normalize_manual_glossary_term_entry_code(item.code)
