"""Fallback masking rule proposals: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackMaskingRuleProposalStatus(StrEnum):
    """Where a fallback masking rule proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackMaskingRuleProposal:
    """A fallback masking rule proposal as the masking rule team keeps it."""

    code: str
    title: str
    capacity: int
    summary: str
    label: str
    status: FallbackMaskingRuleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMaskingRuleProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackMaskingRuleProposalStatus) -> bool:
        match self.status:
            case FallbackMaskingRuleProposalStatus.OPEN:
                match next_:
                    case FallbackMaskingRuleProposalStatus.IN_REVIEW | FallbackMaskingRuleProposalStatus.RESOLVED:
                        return True
                return False
            case FallbackMaskingRuleProposalStatus.IN_REVIEW:
                return next_ == FallbackMaskingRuleProposalStatus.RESOLVED or next_ == FallbackMaskingRuleProposalStatus.ARCHIVED
            case FallbackMaskingRuleProposalStatus.RESOLVED:
                return next_ == FallbackMaskingRuleProposalStatus.ARCHIVED
            case FallbackMaskingRuleProposalStatus.REOPENED:
                match next_:
                    case FallbackMaskingRuleProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMaskingRuleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback masking rule proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> FallbackMaskingRuleProposal:
        return FallbackMaskingRuleProposal(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            summary=self.summary,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_masking_rule_proposal(code: str, title: str) -> FallbackMaskingRuleProposal:
    """Starts a fallback masking rule proposal in status open."""
    return FallbackMaskingRuleProposal(
        code=code,
        title=title,
        capacity=0,
        summary="",
        label="",
        status=FallbackMaskingRuleProposalStatus.OPEN,
    )


class FallbackMaskingRuleProposalRule(Protocol):
    """A rule a fallback masking rule proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMaskingRuleProposal) -> list[str]: ...


@dataclass
class FallbackMaskingRuleProposalLabelLengthRule:
    max_length: int

    def check(self, item: FallbackMaskingRuleProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMaskingRuleProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMaskingRuleProposal) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class FallbackMaskingRuleProposalCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMaskingRuleProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMaskingRuleProposalValidator:
    """Runs every rule of a fallback masking rule proposal."""

    rules: list[FallbackMaskingRuleProposalRule]

    def validate(self, item: FallbackMaskingRuleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMaskingRuleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMaskingRuleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_masking_rule_proposal_validator() -> FallbackMaskingRuleProposalValidator:
    return FallbackMaskingRuleProposalValidator(
        rules=[FallbackMaskingRuleProposalLabelLengthRule(max_length=80), FallbackMaskingRuleProposalCapacityRangeRule(min=86400, max=86400), FallbackMaskingRuleProposalCodePrefixRule(prefix="X")],
    )


class FallbackMaskingRuleProposalStore(Protocol):
    """Keeps fallback masking rule proposals by code."""

    def find(self, code: str) -> FallbackMaskingRuleProposal | None: ...

    def save(self, item: FallbackMaskingRuleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMaskingRuleProposal]: ...


@dataclass
class MemoryFallbackMaskingRuleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMaskingRuleProposal]
    order: list[str]

    def find(self, code: str) -> FallbackMaskingRuleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMaskingRuleProposal) -> None:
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

    def list(self) -> list[FallbackMaskingRuleProposal]:
        out: list[FallbackMaskingRuleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_masking_rule_proposal_store() -> FallbackMaskingRuleProposalStore:
    return MemoryFallbackMaskingRuleProposalStore(items={}, order=[])


@dataclass
class CachedFallbackMaskingRuleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMaskingRuleProposalStore
    entries: dict[str, FallbackMaskingRuleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMaskingRuleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMaskingRuleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMaskingRuleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMaskingRuleProposal]:
        return self.inner.list()


def new_cached_fallback_masking_rule_proposal_store(
    inner: MemoryFallbackMaskingRuleProposalStore,
    ttl: int,
    clock: Clock,
) -> FallbackMaskingRuleProposalStore:
    return CachedFallbackMaskingRuleProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMaskingRuleProposalQuery:
    """Selects fallback masking rule proposals. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMaskingRuleProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMaskingRuleProposal]) -> list[FallbackMaskingRuleProposal]:
        matched: list[FallbackMaskingRuleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_masking_rule_proposals(
    store: FallbackMaskingRuleProposalStore,
    query: FallbackMaskingRuleProposalQuery,
) -> list[FallbackMaskingRuleProposal]:
    return query.apply(store.list())


class FallbackMaskingRuleProposalAdjuster(Protocol):
    """One step of the fallback masking rule proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMaskingRuleProposal, value: float) -> float: ...


@dataclass
class TieredFallbackMaskingRuleProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMaskingRuleProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackMaskingRuleProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMaskingRuleProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackMaskingRuleProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMaskingRuleProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackMaskingRuleProposalEngine:
    """Runs the fallback masking rule proposal steps in order and keeps a trace of each."""

    steps: list[FallbackMaskingRuleProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackMaskingRuleProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackMaskingRuleProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_masking_rule_proposal_engine(flags: Registry) -> FallbackMaskingRuleProposalEngine:
    return FallbackMaskingRuleProposalEngine(
        steps=[TieredFallbackMaskingRuleProposalAdjuster(bounds=[807.0, 5501.0, 6293.0, 7163.0], rates=[0.84, 1.05, 1.19, 1.07]), PercentFallbackMaskingRuleProposalAdjuster(percent=-11.8), FlaggedFallbackMaskingRuleProposalAdjuster(flags=flags, flag="fallback-masking-rule-proposal-lenient", percent=-4.9)],
        trace=[],
        floor=1.0,
        ceiling=26333.1,
    )


@dataclass
class FallbackMaskingRuleProposalView:
    """How screens and exports show a fallback masking rule proposal."""

    code: str
    title: str
    capacity: str
    summary_text: str
    label_text: str
    status_label: str


def to_fallback_masking_rule_proposal_view(item: FallbackMaskingRuleProposal) -> FallbackMaskingRuleProposalView:
    return FallbackMaskingRuleProposalView(
        code=item.code,
        title=item.title,
        capacity=str(item.capacity),
        summary_text=item.summary,
        label_text=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_masking_rule_proposal_views(
    items: list[FallbackMaskingRuleProposal],
) -> list[FallbackMaskingRuleProposalView]:
    views: list[FallbackMaskingRuleProposalView] = []
    for item in items:
        views.append(to_fallback_masking_rule_proposal_view(item))
    return views


def sum_fallback_masking_rule_proposal_view(view: FallbackMaskingRuleProposalView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class FallbackMaskingRuleProposalManager:
    """Moves fallback masking rule proposals through their life cycle and keeps a journal of what it did."""

    store: FallbackMaskingRuleProposalStore
    validator: FallbackMaskingRuleProposalValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMaskingRuleProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMaskingRuleProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMaskingRuleProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback masking rule proposal {code} not found")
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


def new_fallback_masking_rule_proposal_manager(
    store: FallbackMaskingRuleProposalStore,
    clock: Clock,
    flags: Registry,
) -> FallbackMaskingRuleProposalManager:
    return FallbackMaskingRuleProposalManager(
        store=store,
        validator=default_fallback_masking_rule_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_masking_rule_proposal_engine(flags),
    )


def fallback_masking_rule_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15802.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15802.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_masking_rule_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-masking-rule-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_masking_rule_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_fallback_masking_rule_proposal_code(code: str) -> str:
    """Puts a fallback masking rule proposal code in its canonical FMRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FMRP-"):
        return clean
    return f"FMRP-{clean.replace(' ', '-')}"
