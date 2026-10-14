"""Pending query plan agreements: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingQueryPlanAgreementStatus(StrEnum):
    """Where a pending query plan agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingQueryPlanAgreement:
    """One pending query plan agreement, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    label: str
    ratio: float
    status: PendingQueryPlanAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanAgreementStatus) -> bool:
        match self.status:
            case PendingQueryPlanAgreementStatus.NEW:
                return next_ == PendingQueryPlanAgreementStatus.DONE
            case PendingQueryPlanAgreementStatus.QUEUED:
                return next_ == PendingQueryPlanAgreementStatus.DONE
            case PendingQueryPlanAgreementStatus.RUNNING:
                return next_ == PendingQueryPlanAgreementStatus.DONE or next_ == PendingQueryPlanAgreementStatus.FAILED
            case PendingQueryPlanAgreementStatus.DONE:
                return next_ == PendingQueryPlanAgreementStatus.FAILED
        return False

    def move_to(self, next_: PendingQueryPlanAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> PendingQueryPlanAgreement:
        return PendingQueryPlanAgreement(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            label=self.label,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_query_plan_agreement(code: str, title: str) -> PendingQueryPlanAgreement:
    """Starts a pending query plan agreement in status new."""
    return PendingQueryPlanAgreement(
        code=code,
        title=title,
        dataset_id="",
        label="",
        ratio=0.0,
        status=PendingQueryPlanAgreementStatus.NEW,
    )


class PendingQueryPlanAgreementRule(Protocol):
    """A rule a pending query plan agreement must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanAgreement) -> list[str]: ...


@dataclass
class PendingQueryPlanAgreementRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryPlanAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanAgreementCodeLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanAgreementRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryPlanAgreement) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingQueryPlanAgreementTitleLengthRule:
    max_length: int

    def check(self, item: PendingQueryPlanAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryPlanAgreementValidator:
    """Runs every rule of a pending query plan agreement."""

    rules: list[PendingQueryPlanAgreementRule]

    def validate(self, item: PendingQueryPlanAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQueryPlanAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_agreement_validator() -> PendingQueryPlanAgreementValidator:
    return PendingQueryPlanAgreementValidator(
        rules=[PendingQueryPlanAgreementRequiredCodeRule(message="pending query plan agreement needs this field"), PendingQueryPlanAgreementCodeLengthRule(max_length=3600), PendingQueryPlanAgreementRatioRangeRule(min=8.2, max=1759.4), PendingQueryPlanAgreementTitleLengthRule(max_length=120)],
    )


class PendingQueryPlanAgreementStore(Protocol):
    """Keeps pending query plan agreements by code."""

    def find(self, code: str) -> PendingQueryPlanAgreement | None: ...

    def save(self, item: PendingQueryPlanAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanAgreement]: ...


@dataclass
class MemoryPendingQueryPlanAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanAgreement]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanAgreement) -> None:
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

    def list(self) -> list[PendingQueryPlanAgreement]:
        out: list[PendingQueryPlanAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_agreement_store() -> PendingQueryPlanAgreementStore:
    return MemoryPendingQueryPlanAgreementStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanAgreementStore
    entries: dict[str, PendingQueryPlanAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanAgreement]:
        return self.inner.list()


def new_cached_pending_query_plan_agreement_store(
    inner: MemoryPendingQueryPlanAgreementStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanAgreementStore:
    return CachedPendingQueryPlanAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanAgreementQuery:
    """Selects pending query plan agreements. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanAgreement]) -> list[PendingQueryPlanAgreement]:
        matched: list[PendingQueryPlanAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_agreements(
    store: PendingQueryPlanAgreementStore,
    query: PendingQueryPlanAgreementQuery,
) -> list[PendingQueryPlanAgreement]:
    return query.apply(store.list())


class PendingQueryPlanAgreementStep(Protocol):
    """One step of the pending query plan agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanAgreement, value: float) -> float: ...


@dataclass
class FlaggedPendingQueryPlanAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingQueryPlanAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryPlanAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingQueryPlanAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryPlanAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingQueryPlanAgreementEngine:
    """Runs the pending query plan agreement steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingQueryPlanAgreement) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingQueryPlanAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_query_plan_agreement_engine(flags: Registry) -> PendingQueryPlanAgreementEngine:
    return PendingQueryPlanAgreementEngine(
        steps=[FlaggedPendingQueryPlanAgreementAdjuster(flags=flags, flag="pending-query-plan-agreement-regional", percent=0.3), TieredPendingQueryPlanAgreementAdjuster(bounds=[1566.0, 5485.0, 8344.0], rates=[0.83, 1.12, 0.95]), CapPendingQueryPlanAgreementAdjuster(cap=31851.0)],
        trace=[],
        floor=4.8,
        ceiling=53178.9,
    )


@dataclass
class PendingQueryPlanAgreementView:
    """How screens and exports show a pending query plan agreement."""

    code: str
    title: str
    dataset_id_text: str
    label: str
    ratio: str
    status_label: str


def to_pending_query_plan_agreement_view(item: PendingQueryPlanAgreement) -> PendingQueryPlanAgreementView:
    return PendingQueryPlanAgreementView(
        code=item.code,
        title=truncate(item.title, 80),
        dataset_id_text=item.dataset_id,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_agreement_views(
    items: list[PendingQueryPlanAgreement],
) -> list[PendingQueryPlanAgreementView]:
    views: list[PendingQueryPlanAgreementView] = []
    for item in items:
        views.append(to_pending_query_plan_agreement_view(item))
    return views


def sum_pending_query_plan_agreement_view(view: PendingQueryPlanAgreementView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class PendingQueryPlanAgreementManager:
    """Moves pending query plan agreements through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanAgreementStore
    validator: PendingQueryPlanAgreementValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryPlanAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan agreement {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_query_plan_agreement_manager(
    store: PendingQueryPlanAgreementStore,
    clock: Clock,
    flags: Registry,
) -> PendingQueryPlanAgreementManager:
    return PendingQueryPlanAgreementManager(
        store=store,
        validator=default_pending_query_plan_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_plan_agreement_engine(flags),
    )


def probe_pending_query_plan_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-plan-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_query_plan_agreement(score: float) -> str:
    """Names the band a pending query plan agreement score falls in."""
    if score < 7.7:
        return "high"
    if score < 42.6:
        return "elevated"
    return "critical"


def pending_query_plan_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38160.0:
            break
        spent += amount
        accepted += 1
    return accepted
