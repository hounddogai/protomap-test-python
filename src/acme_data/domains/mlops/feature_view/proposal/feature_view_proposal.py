"""Feature view proposals: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.targets.evaluation_proposal import EvaluationProposal
from acme_data.domains.mlops.evaluation.targets.evaluation_target import evaluation_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FeatureViewProposalStatus(StrEnum):
    """Where a feature view proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FeatureViewProposal:
    """The record of a feature view proposal and its current status."""

    code: str
    name: str
    active: bool
    capacity: int
    window_days: int
    status: FeatureViewProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewProposalStatus) -> bool:
        match self.status:
            case FeatureViewProposalStatus.NEW:
                return next_ == FeatureViewProposalStatus.QUEUED or next_ == FeatureViewProposalStatus.RUNNING
            case FeatureViewProposalStatus.QUEUED:
                match next_:
                    case FeatureViewProposalStatus.RUNNING | FeatureViewProposalStatus.DONE:
                        return True
                return False
            case FeatureViewProposalStatus.RUNNING:
                match next_:
                    case FeatureViewProposalStatus.FAILED:
                        return True
                return False
            case FeatureViewProposalStatus.DONE:
                return next_ == FeatureViewProposalStatus.FAILED
        return False

    def move_to(self, next_: FeatureViewProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) - float(self.window_days), 2)

    def copy(self) -> FeatureViewProposal:
        return FeatureViewProposal(
            code=self.code,
            name=self.name,
            active=self.active,
            capacity=self.capacity,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_proposal(code: str, name: str) -> FeatureViewProposal:
    """Starts a feature view proposal in status new."""
    return FeatureViewProposal(
        code=code,
        name=name,
        active=False,
        capacity=0,
        window_days=0,
        status=FeatureViewProposalStatus.NEW,
    )


class FeatureViewProposalRule(Protocol):
    """A rule a feature view proposal must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewProposal) -> list[str]: ...


@dataclass
class FeatureViewProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewProposal) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewProposalCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewProposalRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewProposalRequiredNameRule:
    message: str

    def check(self, item: FeatureViewProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewProposalValidator:
    """Runs every rule of a feature view proposal."""

    rules: list[FeatureViewProposalRule]

    def validate(self, item: FeatureViewProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_proposal_validator() -> FeatureViewProposalValidator:
    return FeatureViewProposalValidator(
        rules=[FeatureViewProposalCapacityRangeRule(min=255, max=255), FeatureViewProposalCodeLengthRule(max_length=255), FeatureViewProposalRequiredCodeRule(message="feature view proposal needs an entry"), FeatureViewProposalRequiredNameRule(message="feature view proposal needs a value")],
    )


class FeatureViewProposalStore(Protocol):
    """Keeps feature view proposals by code."""

    def find(self, code: str) -> FeatureViewProposal | None: ...

    def save(self, item: FeatureViewProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewProposal]: ...


@dataclass
class MemoryFeatureViewProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewProposal]
    order: list[str]

    def find(self, code: str) -> FeatureViewProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewProposal) -> None:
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

    def list(self) -> list[FeatureViewProposal]:
        out: list[FeatureViewProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_proposal_store() -> FeatureViewProposalStore:
    return MemoryFeatureViewProposalStore(items={}, order=[])


@dataclass
class CachedFeatureViewProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewProposalStore
    entries: dict[str, FeatureViewProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewProposal]:
        return self.inner.list()


def new_cached_feature_view_proposal_store(
    inner: MemoryFeatureViewProposalStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewProposalStore:
    return CachedFeatureViewProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewProposalQuery:
    """Selects feature view proposals. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewProposal]) -> list[FeatureViewProposal]:
        matched: list[FeatureViewProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_proposals(
    store: FeatureViewProposalStore,
    query: FeatureViewProposalQuery,
) -> list[FeatureViewProposal]:
    return query.apply(store.list())


class FeatureViewProposalFactor(Protocol):
    """One step of the feature view proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewProposal, value: float) -> float: ...


@dataclass
class FeatureViewProposalCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: FeatureViewProposal, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class NameFeatureViewProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FeatureViewProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFeatureViewProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewProposalEngine:
    """Runs the feature view proposal steps in order and keeps a trace of each."""

    steps: list[FeatureViewProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FeatureViewProposal) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_feature_view_proposal_engine() -> FeatureViewProposalEngine:
    return FeatureViewProposalEngine(
        steps=[FeatureViewProposalCapacityOffsetAdjuster(weight=1.43), NameFeatureViewProposalAdjuster(factors={"west": 1.22, "online": 1.13, "north": 1.37}), CapFeatureViewProposalAdjuster(cap=45777.0)],
        trace=[],
        floor=1.0,
        ceiling=50466.9,
    )


@dataclass
class FeatureViewProposalView:
    """How screens and exports show a feature view proposal."""

    code_text: str
    name: str
    active: str
    capacity: str
    window_days: str
    status_label: str


def to_feature_view_proposal_view(item: FeatureViewProposal) -> FeatureViewProposalView:
    return FeatureViewProposalView(
        code_text=item.code,
        name=item.name,
        active=f"{item.active}",
        capacity=str(item.capacity),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_proposal_views(items: list[FeatureViewProposal]) -> list[FeatureViewProposalView]:
    views: list[FeatureViewProposalView] = []
    for item in items:
        views.append(to_feature_view_proposal_view(item))
    return views


def sum_feature_view_proposal_view(view: FeatureViewProposalView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_window_days = int(view.window_days)
    return float(parsed_capacity) + float(parsed_window_days)


@dataclass
class FeatureViewProposalService:
    """Moves feature view proposals through their life cycle and keeps a journal of what it did."""

    store: FeatureViewProposalStore
    validator: FeatureViewProposalValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view proposal {code} not found")
        result = self.engine.run(item)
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


def new_feature_view_proposal_service(store: FeatureViewProposalStore, clock: Clock) -> FeatureViewProposalService:
    return FeatureViewProposalService(
        store=store,
        validator=default_feature_view_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_proposal_engine(),
    )


def feature_view_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def feature_view_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def feature_view_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_feature_view_proposal(score: float) -> str:
    """Names the band a feature view proposal score falls in."""
    if score < 9.5:
        return "high"
    if score < 94.5:
        return "elevated"
    return "low"


def summarize_evaluation_proposals_for_proposal(items: list[EvaluationProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_feature_view_proposals_from_proposal(items: list[EvaluationProposal]) -> list[FeatureViewProposal]:
    out: list[FeatureViewProposal] = []
    for item in items:
        derived = new_feature_view_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_feature_view_proposal(item: FeatureViewProposal) -> str:
    return evaluation_target_bucket(item.projected_exposure())
