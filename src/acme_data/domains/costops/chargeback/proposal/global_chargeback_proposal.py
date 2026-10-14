"""Global chargeback proposals: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_variance.idle_cluster_agreement import (
    idle_cluster_agreement_weight,
)
from acme_data.domains.costops.idle_cluster.cluster_variance.seasonal_idle_cluster_variance import (
    SeasonalIdleClusterVariance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalChargebackProposalStatus(StrEnum):
    """Where a global chargeback proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalChargebackProposal:
    """The record of a global chargeback proposal and its current status."""

    code: str
    name: str
    budget: float
    sample_rate: float
    weight: float
    score: float
    status: GlobalChargebackProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackProposalStatus) -> bool:
        match self.status:
            case GlobalChargebackProposalStatus.PLANNED:
                match next_:
                    case GlobalChargebackProposalStatus.COMPLETED | GlobalChargebackProposalStatus.CANCELLED:
                        return True
                return False
            case GlobalChargebackProposalStatus.SCHEDULED:
                return next_ == GlobalChargebackProposalStatus.CANCELLED
            case GlobalChargebackProposalStatus.IN_PROGRESS:
                return next_ == GlobalChargebackProposalStatus.CANCELLED
            case GlobalChargebackProposalStatus.COMPLETED:
                return next_ == GlobalChargebackProposalStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalChargebackProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global chargeback proposal'} {self.code}"

    def net_load(self) -> float:
        return round(self.sample_rate - self.weight, 2)

    def copy(self) -> GlobalChargebackProposal:
        return GlobalChargebackProposal(
            code=self.code,
            name=self.name,
            budget=self.budget,
            sample_rate=self.sample_rate,
            weight=self.weight,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_chargeback_proposal(code: str, name: str) -> GlobalChargebackProposal:
    """Starts a global chargeback proposal in status planned."""
    return GlobalChargebackProposal(
        code=code,
        name=name,
        budget=0.0,
        sample_rate=0.0,
        weight=0.0,
        score=0.0,
        status=GlobalChargebackProposalStatus.PLANNED,
    )


class GlobalChargebackProposalRule(Protocol):
    """A rule a global chargeback proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalChargebackProposal) -> list[str]: ...


@dataclass
class GlobalChargebackProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class GlobalChargebackProposalRequiredNameRule:
    message: str

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackProposalBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalChargebackProposalNameLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalChargebackProposalSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalChargebackProposal) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalChargebackProposalValidator:
    """Runs every rule of a global chargeback proposal."""

    rules: list[GlobalChargebackProposalRule]

    def validate(self, item: GlobalChargebackProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalChargebackProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalChargebackProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_chargeback_proposal_validator() -> GlobalChargebackProposalValidator:
    return GlobalChargebackProposalValidator(
        rules=[GlobalChargebackProposalAllowedNameRule(allowed=["primary", "batched", "batched"]), GlobalChargebackProposalRequiredNameRule(message="global chargeback proposal needs this field"), GlobalChargebackProposalBudgetRangeRule(min=1.8, max=543.3), GlobalChargebackProposalNameLengthRule(max_length=1000), GlobalChargebackProposalCodePrefixRule(prefix="X"), GlobalChargebackProposalSampleRateRangeRule(min=6.4, max=445.7)],
    )


class GlobalChargebackProposalStore(Protocol):
    """Keeps global chargeback proposals by code."""

    def find(self, code: str) -> GlobalChargebackProposal | None: ...

    def save(self, item: GlobalChargebackProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalChargebackProposal]: ...


@dataclass
class MemoryGlobalChargebackProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalChargebackProposal]
    order: list[str]

    def find(self, code: str) -> GlobalChargebackProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalChargebackProposal) -> None:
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

    def list(self) -> list[GlobalChargebackProposal]:
        out: list[GlobalChargebackProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_chargeback_proposal_store() -> GlobalChargebackProposalStore:
    return MemoryGlobalChargebackProposalStore(items={}, order=[])


@dataclass
class CachedGlobalChargebackProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalChargebackProposalStore
    entries: dict[str, GlobalChargebackProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalChargebackProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalChargebackProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalChargebackProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalChargebackProposal]:
        return self.inner.list()


def new_cached_global_chargeback_proposal_store(
    inner: MemoryGlobalChargebackProposalStore,
    ttl: int,
    clock: Clock,
) -> GlobalChargebackProposalStore:
    return CachedGlobalChargebackProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalChargebackProposalQuery:
    """Selects global chargeback proposals. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalChargebackProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalChargebackProposal]) -> list[GlobalChargebackProposal]:
        matched: list[GlobalChargebackProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_chargeback_proposals(
    store: GlobalChargebackProposalStore,
    query: GlobalChargebackProposalQuery,
) -> list[GlobalChargebackProposal]:
    return query.apply(store.list())


class GlobalChargebackProposalStep(Protocol):
    """One step of the global chargeback proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float: ...


@dataclass
class FlaggedGlobalChargebackProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalChargebackProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalChargebackProposalSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapGlobalChargebackProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalChargebackProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameGlobalChargebackProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalChargebackProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalChargebackProposalEngine:
    """Runs the global chargeback proposal steps in order and keeps a trace of each."""

    steps: list[GlobalChargebackProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalChargebackProposal) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[GlobalChargebackProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_chargeback_proposal_engine(flags: Registry) -> GlobalChargebackProposalEngine:
    return GlobalChargebackProposalEngine(
        steps=[FlaggedGlobalChargebackProposalAdjuster(flags=flags, flag="global-chargeback-proposal-rolling", percent=2.8), RoundingGlobalChargebackProposalAdjuster(step=0.25), GlobalChargebackProposalSampleRateOffsetAdjuster(weight=1.15), CapGlobalChargebackProposalAdjuster(cap=44543.0), MinimumGlobalChargebackProposalAdjuster(minimum=40.0), NameGlobalChargebackProposalAdjuster(factors={"central": 1.03})],
        trace=[],
        floor=4.2,
        ceiling=17511.3,
    )


@dataclass
class GlobalChargebackProposalDesk:
    """Moves global chargeback proposals through their life cycle and keeps a journal of what it did."""

    store: GlobalChargebackProposalStore
    validator: GlobalChargebackProposalValidator
    clock: Clock
    journal: list[str]
    engine: GlobalChargebackProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalChargebackProposalStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalChargebackProposalStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global chargeback proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_global_chargeback_proposal_desk(
    store: GlobalChargebackProposalStore,
    clock: Clock,
    flags: Registry,
) -> GlobalChargebackProposalDesk:
    return GlobalChargebackProposalDesk(
        store=store,
        validator=default_global_chargeback_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_global_chargeback_proposal_engine(flags),
    )


def normalize_global_chargeback_proposal_code(code: str) -> str:
    """Puts a global chargeback proposal code in its canonical GCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCP-"):
        return clean
    return f"GCP-{clean.replace(' ', '-')}"


def merge_global_chargeback_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_chargeback_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_seasonal_idle_cluster_variances_for_proposal(
    items: list[SeasonalIdleClusterVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_global_chargeback_proposals_from_variance(
    items: list[SeasonalIdleClusterVariance],
) -> list[GlobalChargebackProposal]:
    out: list[GlobalChargebackProposal] = []
    for item in items:
        derived = new_global_chargeback_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_global_chargeback_proposal(item: GlobalChargebackProposal) -> float:
    return idle_cluster_agreement_weight(9, True)
