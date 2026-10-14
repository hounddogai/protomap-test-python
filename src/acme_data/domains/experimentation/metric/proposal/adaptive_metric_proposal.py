"""Adaptive metric proposals: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveMetricProposalStatus(StrEnum):
    """Where a adaptive metric proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveMetricProposal:
    """A adaptive metric proposal as the metric team keeps it."""

    code: str
    name: str
    score: float
    row_count: int
    archived: bool
    margin: float
    pinned: bool
    status: AdaptiveMetricProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMetricProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMetricProposalStatus) -> bool:
        match self.status:
            case AdaptiveMetricProposalStatus.IDLE:
                return next_ == AdaptiveMetricProposalStatus.WARMING
            case AdaptiveMetricProposalStatus.WARMING:
                match next_:
                    case AdaptiveMetricProposalStatus.READY:
                        return True
                return False
            case AdaptiveMetricProposalStatus.READY:
                match next_:
                    case AdaptiveMetricProposalStatus.DRAINING | AdaptiveMetricProposalStatus.STOPPED:
                        return True
                return False
            case AdaptiveMetricProposalStatus.DRAINING:
                match next_:
                    case AdaptiveMetricProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMetricProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive metric proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) * self.margin, 2)

    def copy(self) -> AdaptiveMetricProposal:
        return AdaptiveMetricProposal(
            code=self.code,
            name=self.name,
            score=self.score,
            row_count=self.row_count,
            archived=self.archived,
            margin=self.margin,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_metric_proposal(code: str, name: str) -> AdaptiveMetricProposal:
    """Starts a adaptive metric proposal in status idle."""
    return AdaptiveMetricProposal(
        code=code,
        name=name,
        score=0.0,
        row_count=0,
        archived=False,
        margin=0.0,
        pinned=False,
        status=AdaptiveMetricProposalStatus.IDLE,
    )


class AdaptiveMetricProposalRule(Protocol):
    """A rule a adaptive metric proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMetricProposal) -> list[str]: ...


@dataclass
class AdaptiveMetricProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMetricProposal) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMetricProposalArchivedGuardRule:
    limit: float

    def check(self, item: AdaptiveMetricProposal) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveMetricProposalCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveMetricProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveMetricProposalValidator:
    """Runs every rule of a adaptive metric proposal."""

    rules: list[AdaptiveMetricProposalRule]

    def validate(self, item: AdaptiveMetricProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMetricProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMetricProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_metric_proposal_validator() -> AdaptiveMetricProposalValidator:
    return AdaptiveMetricProposalValidator(
        rules=[AdaptiveMetricProposalMarginRangeRule(min=1.4, max=1504.7), AdaptiveMetricProposalArchivedGuardRule(limit=9.5), AdaptiveMetricProposalCodePrefixRule(prefix="Q")],
    )


class AdaptiveMetricProposalStore(Protocol):
    """Keeps adaptive metric proposals by code."""

    def find(self, code: str) -> AdaptiveMetricProposal | None: ...

    def save(self, item: AdaptiveMetricProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMetricProposal]: ...


@dataclass
class MemoryAdaptiveMetricProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMetricProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveMetricProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMetricProposal) -> None:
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

    def list(self) -> list[AdaptiveMetricProposal]:
        out: list[AdaptiveMetricProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_metric_proposal_store() -> AdaptiveMetricProposalStore:
    return MemoryAdaptiveMetricProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveMetricProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMetricProposalStore
    entries: dict[str, AdaptiveMetricProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMetricProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMetricProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMetricProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMetricProposal]:
        return self.inner.list()


def new_cached_adaptive_metric_proposal_store(
    inner: MemoryAdaptiveMetricProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMetricProposalStore:
    return CachedAdaptiveMetricProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMetricProposalQuery:
    """Selects adaptive metric proposals. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMetricProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMetricProposal]) -> list[AdaptiveMetricProposal]:
        matched: list[AdaptiveMetricProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_metric_proposals(
    store: AdaptiveMetricProposalStore,
    query: AdaptiveMetricProposalQuery,
) -> list[AdaptiveMetricProposal]:
    return query.apply(store.list())


class AdaptiveMetricProposalStep(Protocol):
    """One step of the adaptive metric proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float: ...


@dataclass
class CapAdaptiveMetricProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveMetricProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveMetricProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveMetricProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveMetricProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveMetricProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveMetricProposalEngine:
    """Runs the adaptive metric proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveMetricProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveMetricProposal) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMetricProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_metric_proposal_engine() -> AdaptiveMetricProposalEngine:
    return AdaptiveMetricProposalEngine(
        steps=[CapAdaptiveMetricProposalAdjuster(cap=45954.0), MinimumAdaptiveMetricProposalAdjuster(minimum=45.5), PercentAdaptiveMetricProposalAdjuster(percent=-17.8), TieredAdaptiveMetricProposalAdjuster(bounds=[3939.0, 7327.0, 7455.0, 8982.0], rates=[1.16, 0.84, 1.15, 1.1]), RoundingAdaptiveMetricProposalAdjuster(step=1.0)],
        trace=[],
        floor=2.8,
        ceiling=32770.6,
    )


@dataclass
class AdaptiveMetricProposalView:
    """How screens and exports show a adaptive metric proposal."""

    code: str
    name: str
    score: str
    row_count_text: str
    archived: str
    margin: str
    pinned_text: str
    status_label: str


def to_adaptive_metric_proposal_view(item: AdaptiveMetricProposal) -> AdaptiveMetricProposalView:
    return AdaptiveMetricProposalView(
        code=item.code,
        name=truncate(item.name, 40),
        score=format(item.score, ".2f"),
        row_count_text=str(item.row_count),
        archived=f"{item.archived}",
        margin=format(item.margin, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_metric_proposal_views(items: list[AdaptiveMetricProposal]) -> list[AdaptiveMetricProposalView]:
    views: list[AdaptiveMetricProposalView] = []
    for item in items:
        views.append(to_adaptive_metric_proposal_view(item))
    return views


def sum_adaptive_metric_proposal_view(view: AdaptiveMetricProposalView) -> float:
    parsed_score = float(view.score)
    parsed_row_count = int(view.row_count_text)
    parsed_margin = float(view.margin)
    return parsed_score + float(parsed_row_count) + parsed_margin


@dataclass
class AdaptiveMetricProposalManager:
    """Moves adaptive metric proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveMetricProposalStore
    validator: AdaptiveMetricProposalValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveMetricProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive metric proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveMetricProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive metric proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveMetricProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive metric proposal {code} not found")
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


def new_adaptive_metric_proposal_manager(
    store: AdaptiveMetricProposalStore,
    clock: Clock,
) -> AdaptiveMetricProposalManager:
    return AdaptiveMetricProposalManager(
        store=store,
        validator=default_adaptive_metric_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_metric_proposal_engine(),
    )


def adaptive_metric_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62891.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62891.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_metric_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_metric_proposal_code(code: str) -> str:
    """Puts a adaptive metric proposal code in its canonical AMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AMP-"):
        return clean
    return f"AMP-{clean.replace(' ', '-')}"


def merge_adaptive_metric_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
