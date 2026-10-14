"""Seasonal notebook variances: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.claim.scheduled_cell_run_claim import (
    ScheduledCellRunClaim,
    normalize_scheduled_cell_run_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalNotebookVarianceStatus(StrEnum):
    """Where a seasonal notebook variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalNotebookVariance:
    """The record of a seasonal notebook variance and its current status."""

    code: str
    name: str
    capacity: int
    revision: int
    score: float
    status: SeasonalNotebookVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalNotebookVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalNotebookVarianceStatus) -> bool:
        match self.status:
            case SeasonalNotebookVarianceStatus.CREATED:
                return next_ == SeasonalNotebookVarianceStatus.PUBLISHED or next_ == SeasonalNotebookVarianceStatus.RETIRED
            case SeasonalNotebookVarianceStatus.VALIDATED:
                match next_:
                    case SeasonalNotebookVarianceStatus.PUBLISHED:
                        return True
                return False
            case SeasonalNotebookVarianceStatus.PUBLISHED:
                return next_ == SeasonalNotebookVarianceStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalNotebookVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal notebook variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'seasonal notebook variance'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.score + float(self.capacity), 2)

    def copy(self) -> SeasonalNotebookVariance:
        return SeasonalNotebookVariance(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            revision=self.revision,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_notebook_variance(code: str, name: str) -> SeasonalNotebookVariance:
    """Starts a seasonal notebook variance in status created."""
    return SeasonalNotebookVariance(
        code=code,
        name=name,
        capacity=0,
        revision=0,
        score=0.0,
        status=SeasonalNotebookVarianceStatus.CREATED,
    )


class SeasonalNotebookVarianceRule(Protocol):
    """A rule a seasonal notebook variance must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalNotebookVariance) -> list[str]: ...


@dataclass
class SeasonalNotebookVarianceCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalNotebookVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalNotebookVarianceRequiredCodeRule:
    message: str

    def check(self, item: SeasonalNotebookVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalNotebookVarianceRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalNotebookVariance) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalNotebookVarianceRequiredNameRule:
    message: str

    def check(self, item: SeasonalNotebookVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalNotebookVarianceScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalNotebookVariance) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class SeasonalNotebookVarianceValidator:
    """Runs every rule of a seasonal notebook variance."""

    rules: list[SeasonalNotebookVarianceRule]

    def validate(self, item: SeasonalNotebookVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalNotebookVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalNotebookVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_notebook_variance_validator() -> SeasonalNotebookVarianceValidator:
    return SeasonalNotebookVarianceValidator(
        rules=[SeasonalNotebookVarianceCodePrefixRule(prefix="OPS"), SeasonalNotebookVarianceRequiredCodeRule(message="seasonal notebook variance needs a value"), SeasonalNotebookVarianceRevisionRangeRule(min=1000, max=3600), SeasonalNotebookVarianceRequiredNameRule(message="seasonal notebook variance needs this field"), SeasonalNotebookVarianceScoreRangeRule(min=4.2, max=2067.3)],
    )


class SeasonalNotebookVarianceStore(Protocol):
    """Keeps seasonal notebook variances by code."""

    def find(self, code: str) -> SeasonalNotebookVariance | None: ...

    def save(self, item: SeasonalNotebookVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalNotebookVariance]: ...


@dataclass
class MemorySeasonalNotebookVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalNotebookVariance]
    order: list[str]

    def find(self, code: str) -> SeasonalNotebookVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalNotebookVariance) -> None:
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

    def list(self) -> list[SeasonalNotebookVariance]:
        out: list[SeasonalNotebookVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_notebook_variance_store() -> SeasonalNotebookVarianceStore:
    return MemorySeasonalNotebookVarianceStore(items={}, order=[])


@dataclass
class CachedSeasonalNotebookVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalNotebookVarianceStore
    entries: dict[str, SeasonalNotebookVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalNotebookVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalNotebookVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalNotebookVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalNotebookVariance]:
        return self.inner.list()


def new_cached_seasonal_notebook_variance_store(
    inner: MemorySeasonalNotebookVarianceStore,
    ttl: int,
    clock: Clock,
) -> SeasonalNotebookVarianceStore:
    return CachedSeasonalNotebookVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalNotebookVarianceQuery:
    """Selects seasonal notebook variances. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalNotebookVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalNotebookVariance]) -> list[SeasonalNotebookVariance]:
        matched: list[SeasonalNotebookVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_notebook_variances(
    store: SeasonalNotebookVarianceStore,
    query: SeasonalNotebookVarianceQuery,
) -> list[SeasonalNotebookVariance]:
    return query.apply(store.list())


@dataclass
class SeasonalNotebookVarianceWorkflow:
    """Moves seasonal notebook variances through their life cycle and keeps a journal of what it did."""

    store: SeasonalNotebookVarianceStore
    validator: SeasonalNotebookVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal notebook variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalNotebookVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal notebook variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalNotebookVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_seasonal_notebook_variance_workflow(
    store: SeasonalNotebookVarianceStore,
    clock: Clock,
) -> SeasonalNotebookVarianceWorkflow:
    return SeasonalNotebookVarianceWorkflow(
        store=store,
        validator=default_seasonal_notebook_variance_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_notebook_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def seasonal_notebook_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92831.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92831.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_notebook_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-notebook-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_cell_run_claims_for_variance(items: list[ScheduledCellRunClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_notebook_variances_from_claim(
    items: list[ScheduledCellRunClaim],
) -> list[SeasonalNotebookVariance]:
    out: list[SeasonalNotebookVariance] = []
    for item in items:
        derived = new_seasonal_notebook_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_seasonal_notebook_variance(item: SeasonalNotebookVariance) -> str:
    return normalize_scheduled_cell_run_claim_code(item.code)
