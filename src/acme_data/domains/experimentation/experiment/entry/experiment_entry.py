"""Experiment entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.snapshot.variant_agreement import VariantAgreement
from acme_data.domains.experimentation.variant.snapshot.variant_snapshot import variant_snapshot_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentEntryStatus(StrEnum):
    """Where a experiment entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExperimentEntry:
    """The record of a experiment entry and its current status."""

    code: str
    title: str
    created_at: int
    owner_id: str
    grace_days: int
    attributes: dict[str, str]
    row_count: int
    model_id: str
    status: ExperimentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentEntryStatus) -> bool:
        match self.status:
            case ExperimentEntryStatus.CREATED:
                match next_:
                    case ExperimentEntryStatus.RETIRED:
                        return True
                return False
            case ExperimentEntryStatus.VALIDATED:
                return next_ == ExperimentEntryStatus.PUBLISHED or next_ == ExperimentEntryStatus.RETIRED
            case ExperimentEntryStatus.PUBLISHED:
                return next_ == ExperimentEntryStatus.RETIRED
        return False

    def move_to(self, next_: ExperimentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.created_at) + float(self.grace_days), 2)

    def copy(self) -> ExperimentEntry:
        return ExperimentEntry(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            attributes=self.attributes,
            row_count=self.row_count,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_experiment_entry(code: str, title: str) -> ExperimentEntry:
    """Starts a experiment entry in status created."""
    return ExperimentEntry(
        code=code,
        title=title,
        created_at=0,
        owner_id="",
        grace_days=0,
        attributes={},
        row_count=0,
        model_id="",
        status=ExperimentEntryStatus.CREATED,
    )


class ExperimentEntryRule(Protocol):
    """A rule a experiment entry must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentEntry) -> list[str]: ...


@dataclass
class ExperimentEntryModelIdLengthRule:
    max_length: int

    def check(self, item: ExperimentEntry) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentEntryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentEntry) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentEntryCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentEntryValidator:
    """Runs every rule of a experiment entry."""

    rules: list[ExperimentEntryRule]

    def validate(self, item: ExperimentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_entry_validator() -> ExperimentEntryValidator:
    return ExperimentEntryValidator(
        rules=[ExperimentEntryModelIdLengthRule(max_length=3600), ExperimentEntryGraceDaysRangeRule(min=32, max=120), ExperimentEntryCodePrefixRule(prefix="OPS")],
    )


class ExperimentEntryStore(Protocol):
    """Keeps experiment entries by code."""

    def find(self, code: str) -> ExperimentEntry | None: ...

    def save(self, item: ExperimentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentEntry]: ...


@dataclass
class MemoryExperimentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentEntry]
    order: list[str]

    def find(self, code: str) -> ExperimentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentEntry) -> None:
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

    def list(self) -> list[ExperimentEntry]:
        out: list[ExperimentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_entry_store() -> ExperimentEntryStore:
    return MemoryExperimentEntryStore(items={}, order=[])


@dataclass
class CachedExperimentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentEntryStore
    entries: dict[str, ExperimentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentEntry]:
        return self.inner.list()


def new_cached_experiment_entry_store(
    inner: MemoryExperimentEntryStore,
    ttl: int,
    clock: Clock,
) -> ExperimentEntryStore:
    return CachedExperimentEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentEntryQuery:
    """Selects experiment entries. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentEntry]) -> list[ExperimentEntry]:
        matched: list[ExperimentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_entries(store: ExperimentEntryStore, query: ExperimentEntryQuery) -> list[ExperimentEntry]:
    return query.apply(store.list())


class ExperimentEntryFactor(Protocol):
    """One step of the experiment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentEntry, value: float) -> float: ...


@dataclass
class FlaggedExperimentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExperimentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExperimentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleExperimentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapExperimentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExperimentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentEntryEngine:
    """Runs the experiment entry steps in order and keeps a trace of each."""

    steps: list[ExperimentEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentEntry) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ExperimentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_entry_engine(flags: Registry) -> ExperimentEntryEngine:
    return ExperimentEntryEngine(
        steps=[FlaggedExperimentEntryAdjuster(flags=flags, flag="experiment-entry-manual", percent=10.0), RoundingExperimentEntryAdjuster(step=0.05), TieredExperimentEntryAdjuster(bounds=[172.0, 6268.0], rates=[0.99, 0.95]), TitleExperimentEntryAdjuster(factors={"north": 1.27, "retail": 1.36}), CapExperimentEntryAdjuster(cap=18628.0), MinimumExperimentEntryAdjuster(minimum=3.9)],
        trace=[],
        floor=0.5,
        ceiling=90511.1,
    )


@dataclass
class ExperimentEntryView:
    """How screens and exports show a experiment entry."""

    code: str
    title: str
    created_at_text: str
    owner_id: str
    grace_days: str
    row_count_text: str
    model_id_text: str
    status_label: str


def to_experiment_entry_view(item: ExperimentEntry) -> ExperimentEntryView:
    return ExperimentEntryView(
        code=item.code,
        title=item.title,
        created_at_text=str(item.created_at),
        owner_id=item.owner_id,
        grace_days=str(item.grace_days),
        row_count_text=str(item.row_count),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_entry_views(items: list[ExperimentEntry]) -> list[ExperimentEntryView]:
    views: list[ExperimentEntryView] = []
    for item in items:
        views.append(to_experiment_entry_view(item))
    return views


def sum_experiment_entry_view(view: ExperimentEntryView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_grace_days = int(view.grace_days)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + float(parsed_grace_days) + float(parsed_row_count)


@dataclass
class ExperimentEntryReport:
    """Totals of experiment entries by title."""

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


def build_experiment_entry_report(title: str, items: list[ExperimentEntry], clock: Clock) -> ExperimentEntryReport:
    groups: dict[str, list[ExperimentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ExperimentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentEntryDesk:
    """Moves experiment entries through their life cycle and keeps a journal of what it did."""

    store: ExperimentEntryStore
    validator: ExperimentEntryValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_experiment_entry_desk(store: ExperimentEntryStore, clock: Clock, flags: Registry) -> ExperimentEntryDesk:
    return ExperimentEntryDesk(
        store=store,
        validator=default_experiment_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_entry_engine(flags),
    )


def normalize_experiment_entry_code(code: str) -> str:
    """Puts a experiment entry code in its canonical EE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EE-"):
        return clean
    return f"EE-{clean.replace(' ', '-')}"


def experiment_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_variant_agreements_for_entry(items: list[VariantAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_experiment_entries_from_agreement(items: list[VariantAgreement]) -> list[ExperimentEntry]:
    out: list[ExperimentEntry] = []
    for item in items:
        derived = new_experiment_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_experiment_entry(item: ExperimentEntry) -> float:
    return variant_snapshot_weight(2, True)
