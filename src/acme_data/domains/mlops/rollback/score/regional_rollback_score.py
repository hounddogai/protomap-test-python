"""Regional rollback scores: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.plan.deployment_batch import deployment_batch_bucket
from acme_data.domains.mlops.deployment.plan.deployment_ledger import DeploymentLedger
from acme_data.domains.mlops.training_run.estimate.training_run_assignment import TrainingRunAssignment
from acme_data.domains.mlops.training_run.estimate.training_run_estimate import normalize_training_run_estimate_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalRollbackScoreStatus(StrEnum):
    """Where a regional rollback score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalRollbackScore:
    """A regional rollback score as the rollback team keeps it."""

    code: str
    name: str
    pinned: bool
    floor_value: float
    attributes: dict[str, str]
    segment: str
    revision: int
    column: str
    status: RegionalRollbackScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRollbackScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalRollbackScoreStatus) -> bool:
        match self.status:
            case RegionalRollbackScoreStatus.CREATED:
                match next_:
                    case RegionalRollbackScoreStatus.VALIDATED | RegionalRollbackScoreStatus.RETIRED:
                        return True
                return False
            case RegionalRollbackScoreStatus.VALIDATED:
                return next_ == RegionalRollbackScoreStatus.PUBLISHED or next_ == RegionalRollbackScoreStatus.RETIRED
            case RegionalRollbackScoreStatus.PUBLISHED:
                return next_ == RegionalRollbackScoreStatus.RETIRED
        return False

    def move_to(self, next_: RegionalRollbackScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rollback score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'regional rollback score'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.floor_value * float(self.revision), 2)

    def copy(self) -> RegionalRollbackScore:
        return RegionalRollbackScore(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            floor_value=self.floor_value,
            attributes=self.attributes,
            segment=self.segment,
            revision=self.revision,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_rollback_score(code: str, name: str) -> RegionalRollbackScore:
    """Starts a regional rollback score in status created."""
    return RegionalRollbackScore(
        code=code,
        name=name,
        pinned=False,
        floor_value=0.0,
        attributes={},
        segment="",
        revision=0,
        column="",
        status=RegionalRollbackScoreStatus.CREATED,
    )


class RegionalRollbackScoreRule(Protocol):
    """A rule a regional rollback score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRollbackScore) -> list[str]: ...


@dataclass
class RegionalRollbackScoreSegmentLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackScore) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackScoreColumnLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackScoreCodePrefixRule:
    prefix: str

    def check(self, item: RegionalRollbackScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalRollbackScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalRollbackScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RegionalRollbackScoreRequiredColumnRule:
    message: str

    def check(self, item: RegionalRollbackScore) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRollbackScoreValidator:
    """Runs every rule of a regional rollback score."""

    rules: list[RegionalRollbackScoreRule]

    def validate(self, item: RegionalRollbackScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRollbackScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRollbackScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rollback_score_validator() -> RegionalRollbackScoreValidator:
    return RegionalRollbackScoreValidator(
        rules=[RegionalRollbackScoreSegmentLengthRule(max_length=86400), RegionalRollbackScoreColumnLengthRule(max_length=32), RegionalRollbackScoreCodePrefixRule(prefix="ACM"), RegionalRollbackScoreAllowedCodeRule(allowed=["batched", "tiered", "batched"]), RegionalRollbackScoreRequiredColumnRule(message="regional rollback score needs this field")],
    )


class RegionalRollbackScoreStore(Protocol):
    """Keeps regional rollback scores by code."""

    def find(self, code: str) -> RegionalRollbackScore | None: ...

    def save(self, item: RegionalRollbackScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRollbackScore]: ...


@dataclass
class MemoryRegionalRollbackScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRollbackScore]
    order: list[str]

    def find(self, code: str) -> RegionalRollbackScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRollbackScore) -> None:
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

    def list(self) -> list[RegionalRollbackScore]:
        out: list[RegionalRollbackScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rollback_score_store() -> RegionalRollbackScoreStore:
    return MemoryRegionalRollbackScoreStore(items={}, order=[])


@dataclass
class CachedRegionalRollbackScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRollbackScoreStore
    entries: dict[str, RegionalRollbackScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRollbackScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRollbackScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRollbackScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRollbackScore]:
        return self.inner.list()


def new_cached_regional_rollback_score_store(
    inner: MemoryRegionalRollbackScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalRollbackScoreStore:
    return CachedRegionalRollbackScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRollbackScoreQuery:
    """Selects regional rollback scores. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRollbackScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRollbackScore]) -> list[RegionalRollbackScore]:
        matched: list[RegionalRollbackScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rollback_scores(
    store: RegionalRollbackScoreStore,
    query: RegionalRollbackScoreQuery,
) -> list[RegionalRollbackScore]:
    return query.apply(store.list())


@dataclass
class RegionalRollbackScoreReport:
    """Totals of regional rollback scores by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_rollback_score_report(
    title: str,
    items: list[RegionalRollbackScore],
    clock: Clock,
) -> RegionalRollbackScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalRollbackScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalRollbackScoreService:
    """Moves regional rollback scores through their life cycle and keeps a journal of what it did."""

    store: RegionalRollbackScoreStore
    validator: RegionalRollbackScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rollback score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalRollbackScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rollback score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalRollbackScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_regional_rollback_score_service(
    store: RegionalRollbackScoreStore,
    clock: Clock,
) -> RegionalRollbackScoreService:
    return RegionalRollbackScoreService(
        store=store,
        validator=default_regional_rollback_score_validator(),
        clock=clock,
        journal=[],
    )


def regional_rollback_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46097.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46097.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_rollback_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_rollback_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_training_run_assignments_for_score(items: list[TrainingRunAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_regional_rollback_scores_from_assignment(
    items: list[TrainingRunAssignment],
) -> list[RegionalRollbackScore]:
    out: list[RegionalRollbackScore] = []
    for item in items:
        derived = new_regional_rollback_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_regional_rollback_score(item: RegionalRollbackScore) -> str:
    return normalize_training_run_estimate_code(item.code)


def summarize_deployment_ledgers_for_score(items: list[DeploymentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_rollback_scores_from_ledger(items: list[DeploymentLedger]) -> list[RegionalRollbackScore]:
    out: list[RegionalRollbackScore] = []
    for item in items:
        derived = new_regional_rollback_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_regional_rollback_score(item: RegionalRollbackScore) -> str:
    return deployment_batch_bucket(item.adjusted_load())
