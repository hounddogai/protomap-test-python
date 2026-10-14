"""Analysis entries: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.template.exposure_segment import ExposureSegment
from acme_data.domains.experimentation.exposure.template.exposure_template import normalize_exposure_template_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisEntryStatus(StrEnum):
    """Where a analysis entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisEntry:
    """A analysis entry. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    maximum: float
    drift: float
    budget: float
    version: int
    floor_value: float
    sample_rate: float
    archived: bool
    status: AnalysisEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisEntryStatus) -> bool:
        match self.status:
            case AnalysisEntryStatus.REQUESTED:
                return next_ == AnalysisEntryStatus.GRANTED or next_ == AnalysisEntryStatus.REVOKED
            case AnalysisEntryStatus.GRANTED:
                match next_:
                    case AnalysisEntryStatus.EXPIRED:
                        return True
                return False
            case AnalysisEntryStatus.REVOKED:
                match next_:
                    case AnalysisEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'analysis entry'} {self.code}"

    def projected_value(self) -> float:
        return round(self.maximum - self.budget, 2)

    def copy(self) -> AnalysisEntry:
        return AnalysisEntry(
            code=self.code,
            name=self.name,
            label=self.label,
            maximum=self.maximum,
            drift=self.drift,
            budget=self.budget,
            version=self.version,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_entry(code: str, name: str) -> AnalysisEntry:
    """Starts a analysis entry in status requested."""
    return AnalysisEntry(
        code=code,
        name=name,
        label="",
        maximum=0.0,
        drift=0.0,
        budget=0.0,
        version=0,
        floor_value=0.0,
        sample_rate=0.0,
        archived=False,
        status=AnalysisEntryStatus.REQUESTED,
    )


class AnalysisEntryRule(Protocol):
    """A rule a analysis entry must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisEntry) -> list[str]: ...


@dataclass
class AnalysisEntryDriftRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisEntry) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisEntryCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisEntryRequiredLabelRule:
    message: str

    def check(self, item: AnalysisEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisEntryVersionRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisEntry) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisEntryRequiredNameRule:
    message: str

    def check(self, item: AnalysisEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisEntryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisEntry) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisEntryValidator:
    """Runs every rule of a analysis entry."""

    rules: list[AnalysisEntryRule]

    def validate(self, item: AnalysisEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_entry_validator() -> AnalysisEntryValidator:
    return AnalysisEntryValidator(
        rules=[AnalysisEntryDriftRangeRule(min=6.4, max=2271.8), AnalysisEntryCodePrefixRule(prefix="ACM"), AnalysisEntryRequiredLabelRule(message="analysis entry needs an entry"), AnalysisEntryVersionRangeRule(min=16, max=86400), AnalysisEntryRequiredNameRule(message="analysis entry needs an entry"), AnalysisEntryBudgetRangeRule(min=5.5, max=206.2)],
    )


class AnalysisEntryStore(Protocol):
    """Keeps analysis entries by code."""

    def find(self, code: str) -> AnalysisEntry | None: ...

    def save(self, item: AnalysisEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisEntry]: ...


@dataclass
class MemoryAnalysisEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisEntry]
    order: list[str]

    def find(self, code: str) -> AnalysisEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisEntry) -> None:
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

    def list(self) -> list[AnalysisEntry]:
        out: list[AnalysisEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_entry_store() -> AnalysisEntryStore:
    return MemoryAnalysisEntryStore(items={}, order=[])


@dataclass
class CachedAnalysisEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisEntryStore
    entries: dict[str, AnalysisEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisEntry]:
        return self.inner.list()


def new_cached_analysis_entry_store(inner: MemoryAnalysisEntryStore, ttl: int, clock: Clock) -> AnalysisEntryStore:
    return CachedAnalysisEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisEntryQuery:
    """Selects analysis entries. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisEntry]) -> list[AnalysisEntry]:
        matched: list[AnalysisEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_entries(store: AnalysisEntryStore, query: AnalysisEntryQuery) -> list[AnalysisEntry]:
    return query.apply(store.list())


class AnalysisEntryAdjuster(Protocol):
    """One step of the analysis entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisEntry, value: float) -> float: ...


@dataclass
class PercentAnalysisEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAnalysisEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAnalysisEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameAnalysisEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AnalysisEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisEntryEngine:
    """Runs the analysis entry steps in order and keeps a trace of each."""

    steps: list[AnalysisEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AnalysisEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_analysis_entry_engine() -> AnalysisEntryEngine:
    return AnalysisEntryEngine(
        steps=[PercentAnalysisEntryAdjuster(percent=23.3), TieredAnalysisEntryAdjuster(bounds=[1011.0, 3667.0], rates=[1.01, 1.05]), MinimumAnalysisEntryAdjuster(minimum=15.6), NameAnalysisEntryAdjuster(factors={"south": 1.38, "east": 1.32})],
        trace=[],
        floor=1.0,
        ceiling=97467.9,
    )


@dataclass
class AnalysisEntryReport:
    """Totals of analysis entries by name."""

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


def build_analysis_entry_report(title: str, items: list[AnalysisEntry], clock: Clock) -> AnalysisEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11589.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11589.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_analysis_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_analysis_entry_code(code: str) -> str:
    """Puts a analysis entry code in its canonical AE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AE-"):
        return clean
    return f"AE-{clean.replace(' ', '-')}"


def summarize_exposure_segments_for_entry(items: list[ExposureSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_analysis_entries_from_segment(items: list[ExposureSegment]) -> list[AnalysisEntry]:
    out: list[AnalysisEntry] = []
    for item in items:
        derived = new_analysis_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_analysis_entry(item: AnalysisEntry) -> str:
    return normalize_exposure_template_code(item.code)
