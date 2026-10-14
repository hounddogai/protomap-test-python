"""Export preferences: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.score.global_notebook_audit import global_notebook_audit_bucket
from acme_data.domains.notebooks.notebook.score.pending_notebook_score import PendingNotebookScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExportPreferenceStatus(StrEnum):
    """Where a export preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportPreference:
    """A export preference. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    locale: str
    priority: int
    budget: float
    bytes_scanned: int
    cost: float
    description: str
    freshness_hours: int
    status: ExportPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportPreferenceStatus) -> bool:
        match self.status:
            case ExportPreferenceStatus.REQUESTED:
                return next_ == ExportPreferenceStatus.GRANTED or next_ == ExportPreferenceStatus.EXPIRED
            case ExportPreferenceStatus.GRANTED:
                return next_ == ExportPreferenceStatus.REVOKED or next_ == ExportPreferenceStatus.EXPIRED
            case ExportPreferenceStatus.REVOKED:
                return next_ == ExportPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: ExportPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export preference'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.priority), 2)

    def copy(self) -> ExportPreference:
        return ExportPreference(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            locale=self.locale,
            priority=self.priority,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            cost=self.cost,
            description=self.description,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_export_preference(code: str, name: str) -> ExportPreference:
    """Starts a export preference in status requested."""
    return ExportPreference(
        code=code,
        name=name,
        row_count=0,
        locale="",
        priority=0,
        budget=0.0,
        bytes_scanned=0,
        cost=0.0,
        description="",
        freshness_hours=0,
        status=ExportPreferenceStatus.REQUESTED,
    )


class ExportPreferenceRule(Protocol):
    """A rule a export preference must pass. Check returns its problems, or none."""

    def check(self, item: ExportPreference) -> list[str]: ...


@dataclass
class ExportPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ExportPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportPreferenceRequiredLocaleRule:
    message: str

    def check(self, item: ExportPreference) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportPreferenceLocaleLengthRule:
    max_length: int

    def check(self, item: ExportPreference) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportPreferenceNameLengthRule:
    max_length: int

    def check(self, item: ExportPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportPreferenceValidator:
    """Runs every rule of a export preference."""

    rules: list[ExportPreferenceRule]

    def validate(self, item: ExportPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_preference_validator() -> ExportPreferenceValidator:
    return ExportPreferenceValidator(
        rules=[ExportPreferenceCodePrefixRule(prefix="REF"), ExportPreferenceRequiredLocaleRule(message="export preference needs a value"), ExportPreferenceLocaleLengthRule(max_length=80), ExportPreferenceNameLengthRule(max_length=64)],
    )


class ExportPreferenceStore(Protocol):
    """Keeps export preferences by code."""

    def find(self, code: str) -> ExportPreference | None: ...

    def save(self, item: ExportPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportPreference]: ...


@dataclass
class MemoryExportPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportPreference]
    order: list[str]

    def find(self, code: str) -> ExportPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportPreference) -> None:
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

    def list(self) -> list[ExportPreference]:
        out: list[ExportPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_preference_store() -> ExportPreferenceStore:
    return MemoryExportPreferenceStore(items={}, order=[])


@dataclass
class CachedExportPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportPreferenceStore
    entries: dict[str, ExportPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportPreference]:
        return self.inner.list()


def new_cached_export_preference_store(
    inner: MemoryExportPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ExportPreferenceStore:
    return CachedExportPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportPreferenceQuery:
    """Selects export preferences. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportPreference]) -> list[ExportPreference]:
        matched: list[ExportPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_preferences(store: ExportPreferenceStore, query: ExportPreferenceQuery) -> list[ExportPreference]:
    return query.apply(store.list())


class ExportPreferenceFactor(Protocol):
    """One step of the export preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportPreference, value: float) -> float: ...


@dataclass
class ExportPreferenceBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ExportPreference, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumExportPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExportPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExportPreferenceEngine:
    """Runs the export preference steps in order and keeps a trace of each."""

    steps: list[ExportPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportPreference) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_preference_engine(flags: Registry) -> ExportPreferenceEngine:
    return ExportPreferenceEngine(
        steps=[ExportPreferenceBudgetOffsetAdjuster(weight=0.56), MinimumExportPreferenceAdjuster(minimum=11.4), FlaggedExportPreferenceAdjuster(flags=flags, flag="export-preference-scheduled", percent=9.7), TieredExportPreferenceAdjuster(bounds=[1782.0, 2244.0], rates=[0.98, 1.09])],
        trace=[],
        floor=3.8,
        ceiling=29391.9,
    )


@dataclass
class ExportPreferenceWorkflow:
    """Moves export preferences through their life cycle and keeps a journal of what it did."""

    store: ExportPreferenceStore
    validator: ExportPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ExportPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportPreferenceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportPreferenceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export preference {code} not found")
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


def new_export_preference_workflow(
    store: ExportPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> ExportPreferenceWorkflow:
    return ExportPreferenceWorkflow(
        store=store,
        validator=default_export_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_export_preference_engine(flags),
    )


def normalize_export_preference_code(code: str) -> str:
    """Puts a export preference code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def export_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_export_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_notebook_scores_for_preference(items: list[PendingNotebookScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_export_preferences_from_score(items: list[PendingNotebookScore]) -> list[ExportPreference]:
    out: list[ExportPreference] = []
    for item in items:
        derived = new_export_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_export_preference(item: ExportPreference) -> str:
    return global_notebook_audit_bucket(item.effective_load())
