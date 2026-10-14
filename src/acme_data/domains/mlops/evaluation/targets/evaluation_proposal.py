"""Evaluation proposals: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.agreement.training_run_agreement import TrainingRunAgreement
from acme_data.domains.mlops.training_run.agreement.training_run_summary import training_run_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class EvaluationProposalStatus(StrEnum):
    """Where a evaluation proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class EvaluationProposal:
    """One evaluation proposal, with what the planners need to act on it."""

    code: str
    title: str
    ceiling: float
    window_days: int
    created_at: int
    status: EvaluationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationProposalStatus) -> bool:
        match self.status:
            case EvaluationProposalStatus.REQUESTED:
                match next_:
                    case EvaluationProposalStatus.REVOKED:
                        return True
                return False
            case EvaluationProposalStatus.GRANTED:
                return next_ == EvaluationProposalStatus.EXPIRED
            case EvaluationProposalStatus.REVOKED:
                return next_ == EvaluationProposalStatus.EXPIRED
        return False

    def move_to(self, next_: EvaluationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.window_days) + float(self.created_at), 2)

    def copy(self) -> EvaluationProposal:
        return EvaluationProposal(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            window_days=self.window_days,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_proposal(code: str, title: str) -> EvaluationProposal:
    """Starts a evaluation proposal in status requested."""
    return EvaluationProposal(
        code=code,
        title=title,
        ceiling=0.0,
        window_days=0,
        created_at=0,
        status=EvaluationProposalStatus.REQUESTED,
    )


class EvaluationProposalRule(Protocol):
    """A rule a evaluation proposal must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationProposal) -> list[str]: ...


@dataclass
class EvaluationProposalRequiredTitleRule:
    message: str

    def check(self, item: EvaluationProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationProposalCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationProposal) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class EvaluationProposalRequiredCodeRule:
    message: str

    def check(self, item: EvaluationProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationProposalCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationProposalValidator:
    """Runs every rule of a evaluation proposal."""

    rules: list[EvaluationProposalRule]

    def validate(self, item: EvaluationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_proposal_validator() -> EvaluationProposalValidator:
    return EvaluationProposalValidator(
        rules=[EvaluationProposalRequiredTitleRule(message="evaluation proposal needs this field"), EvaluationProposalCreatedAtRangeRule(min=1000, max=3600), EvaluationProposalRequiredCodeRule(message="evaluation proposal needs an entry"), EvaluationProposalCodePrefixRule(prefix="Q")],
    )


class EvaluationProposalStore(Protocol):
    """Keeps evaluation proposals by code."""

    def find(self, code: str) -> EvaluationProposal | None: ...

    def save(self, item: EvaluationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationProposal]: ...


@dataclass
class MemoryEvaluationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationProposal]
    order: list[str]

    def find(self, code: str) -> EvaluationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationProposal) -> None:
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

    def list(self) -> list[EvaluationProposal]:
        out: list[EvaluationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_proposal_store() -> EvaluationProposalStore:
    return MemoryEvaluationProposalStore(items={}, order=[])


@dataclass
class CachedEvaluationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationProposalStore
    entries: dict[str, EvaluationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationProposal]:
        return self.inner.list()


def new_cached_evaluation_proposal_store(
    inner: MemoryEvaluationProposalStore,
    ttl: int,
    clock: Clock,
) -> EvaluationProposalStore:
    return CachedEvaluationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationProposalQuery:
    """Selects evaluation proposals. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationProposal]) -> list[EvaluationProposal]:
        matched: list[EvaluationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_proposals(
    store: EvaluationProposalStore,
    query: EvaluationProposalQuery,
) -> list[EvaluationProposal]:
    return query.apply(store.list())


class EvaluationProposalModifier(Protocol):
    """One step of the evaluation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationProposal, value: float) -> float: ...


@dataclass
class MinimumEvaluationProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredEvaluationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentEvaluationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationProposalEngine:
    """Runs the evaluation proposal steps in order and keeps a trace of each."""

    steps: list[EvaluationProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationProposal) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[EvaluationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_proposal_engine() -> EvaluationProposalEngine:
    return EvaluationProposalEngine(
        steps=[MinimumEvaluationProposalAdjuster(minimum=19.6), TieredEvaluationProposalAdjuster(bounds=[2730.0, 7314.0, 8170.0], rates=[1.02, 1.0, 1.17]), PercentEvaluationProposalAdjuster(percent=-17.3)],
        trace=[],
        floor=4.0,
        ceiling=77896.0,
    )


@dataclass
class EvaluationProposalCoordinator:
    """Moves evaluation proposals through their life cycle and keeps a journal of what it did."""

    store: EvaluationProposalStore
    validator: EvaluationProposalValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation proposal {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_evaluation_proposal_coordinator(
    store: EvaluationProposalStore,
    clock: Clock,
) -> EvaluationProposalCoordinator:
    return EvaluationProposalCoordinator(
        store=store,
        validator=default_evaluation_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_proposal_engine(),
    )


def evaluation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_evaluation_proposal_code(code: str) -> str:
    """Puts a evaluation proposal code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def evaluation_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_training_run_agreements_for_proposal(items: list[TrainingRunAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_evaluation_proposals_from_agreement(items: list[TrainingRunAgreement]) -> list[EvaluationProposal]:
    out: list[EvaluationProposal] = []
    for item in items:
        derived = new_evaluation_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_evaluation_proposal(item: EvaluationProposal) -> float:
    return training_run_summary_weight(2, True)
