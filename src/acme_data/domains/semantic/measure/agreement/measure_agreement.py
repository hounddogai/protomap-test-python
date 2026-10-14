"""Measure agreements: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.summary.cache_entry_checkpoint import CacheEntryCheckpoint
from acme_data.domains.semantic.cache_entry.summary.cache_entry_summary import classify_cache_entry_summary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureAgreementStatus(StrEnum):
    """Where a measure agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MeasureAgreement:
    """One measure agreement, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    sample_rate: float
    rate: float
    status: MeasureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureAgreementStatus) -> bool:
        match self.status:
            case MeasureAgreementStatus.CREATED:
                match next_:
                    case MeasureAgreementStatus.VALIDATED | MeasureAgreementStatus.PUBLISHED:
                        return True
                return False
            case MeasureAgreementStatus.VALIDATED:
                return next_ == MeasureAgreementStatus.PUBLISHED or next_ == MeasureAgreementStatus.RETIRED
            case MeasureAgreementStatus.PUBLISHED:
                match next_:
                    case MeasureAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.rate - self.sample_rate, 2)

    def copy(self) -> MeasureAgreement:
        return MeasureAgreement(
            code=self.code,
            title=self.title,
            country=self.country,
            sample_rate=self.sample_rate,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_measure_agreement(code: str, title: str) -> MeasureAgreement:
    """Starts a measure agreement in status created."""
    return MeasureAgreement(
        code=code,
        title=title,
        country="",
        sample_rate=0.0,
        rate=0.0,
        status=MeasureAgreementStatus.CREATED,
    )


class MeasureAgreementRule(Protocol):
    """A rule a measure agreement must pass. Check returns its problems, or none."""

    def check(self, item: MeasureAgreement) -> list[str]: ...


@dataclass
class MeasureAgreementCountryLengthRule:
    max_length: int

    def check(self, item: MeasureAgreement) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAgreementAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MeasureAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class MeasureAgreementRequiredCountryRule:
    message: str

    def check(self, item: MeasureAgreement) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureAgreementCodeLengthRule:
    max_length: int

    def check(self, item: MeasureAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAgreementValidator:
    """Runs every rule of a measure agreement."""

    rules: list[MeasureAgreementRule]

    def validate(self, item: MeasureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_agreement_validator() -> MeasureAgreementValidator:
    return MeasureAgreementValidator(
        rules=[MeasureAgreementCountryLengthRule(max_length=64), MeasureAgreementAllowedTitleRule(allowed=["default", "weighted"]), MeasureAgreementRequiredCountryRule(message="measure agreement needs an entry"), MeasureAgreementCodeLengthRule(max_length=1000)],
    )


class MeasureAgreementStore(Protocol):
    """Keeps measure agreements by code."""

    def find(self, code: str) -> MeasureAgreement | None: ...

    def save(self, item: MeasureAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureAgreement]: ...


@dataclass
class MemoryMeasureAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureAgreement]
    order: list[str]

    def find(self, code: str) -> MeasureAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureAgreement) -> None:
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

    def list(self) -> list[MeasureAgreement]:
        out: list[MeasureAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_agreement_store() -> MeasureAgreementStore:
    return MemoryMeasureAgreementStore(items={}, order=[])


@dataclass
class CachedMeasureAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureAgreementStore
    entries: dict[str, MeasureAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureAgreement]:
        return self.inner.list()


def new_cached_measure_agreement_store(
    inner: MemoryMeasureAgreementStore,
    ttl: int,
    clock: Clock,
) -> MeasureAgreementStore:
    return CachedMeasureAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureAgreementQuery:
    """Selects measure agreements. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureAgreement) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureAgreement]) -> list[MeasureAgreement]:
        matched: list[MeasureAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_agreements(store: MeasureAgreementStore, query: MeasureAgreementQuery) -> list[MeasureAgreement]:
    return query.apply(store.list())


class MeasureAgreementAdjuster(Protocol):
    """One step of the measure agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureAgreement, value: float) -> float: ...


@dataclass
class CountryMeasureAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: MeasureAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMeasureAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureAgreementSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: MeasureAgreement, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedMeasureAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureAgreementEngine:
    """Runs the measure agreement steps in order and keeps a trace of each."""

    steps: list[MeasureAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureAgreement) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_agreement_engine(flags: Registry) -> MeasureAgreementEngine:
    return MeasureAgreementEngine(
        steps=[CountryMeasureAgreementAdjuster(factors={"west": 1.35, "online": 1.39}), TieredMeasureAgreementAdjuster(bounds=[3107.0, 8355.0], rates=[1.08, 0.89]), MeasureAgreementSampleRateOffsetAdjuster(weight=0.65), FlaggedMeasureAgreementAdjuster(flags=flags, flag="measure-agreement-legacy", percent=8.4)],
        trace=[],
        floor=1.4,
        ceiling=7356.9,
    )


@dataclass
class MeasureAgreementView:
    """How screens and exports show a measure agreement."""

    code: str
    title_text: str
    country_text: str
    sample_rate: str
    rate_text: str
    status_label: str


def to_measure_agreement_view(item: MeasureAgreement) -> MeasureAgreementView:
    return MeasureAgreementView(
        code=item.code,
        title_text=item.title,
        country_text=item.country,
        sample_rate=format(item.sample_rate, ".2f"),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_agreement_views(items: list[MeasureAgreement]) -> list[MeasureAgreementView]:
    views: list[MeasureAgreementView] = []
    for item in items:
        views.append(to_measure_agreement_view(item))
    return views


def sum_measure_agreement_view(view: MeasureAgreementView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_rate = float(view.rate_text)
    return parsed_sample_rate + parsed_rate


@dataclass
class MeasureAgreementReport:
    """Totals of measure agreements by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_measure_agreement_report(
    title: str,
    items: list[MeasureAgreement],
    clock: Clock,
) -> MeasureAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return MeasureAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureAgreementManager:
    """Moves measure agreements through their life cycle and keeps a journal of what it did."""

    store: MeasureAgreementStore
    validator: MeasureAgreementValidator
    clock: Clock
    journal: list[str]
    engine: MeasureAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure agreement {code} not found")
        result = self.engine.compute(item)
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


def new_measure_agreement_manager(
    store: MeasureAgreementStore,
    clock: Clock,
    flags: Registry,
) -> MeasureAgreementManager:
    return MeasureAgreementManager(
        store=store,
        validator=default_measure_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_agreement_engine(flags),
    )


def probe_measure_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91018.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91018.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_cache_entry_checkpoints_for_agreement(items: list[CacheEntryCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_measure_agreements_from_checkpoint(items: list[CacheEntryCheckpoint]) -> list[MeasureAgreement]:
    out: list[MeasureAgreement] = []
    for item in items:
        derived = new_measure_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_measure_agreement(item: MeasureAgreement) -> str:
    return classify_cache_entry_summary(item.projected_load())
