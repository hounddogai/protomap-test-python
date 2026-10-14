"""Legacy check run proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCheckRunProposalStatus(StrEnum):
    """Where a legacy check run proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyCheckRunProposal:
    """One legacy check run proposal, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    reviewer: str
    tags: list[str]
    expires_at: int
    dataset_id: str
    status: LegacyCheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunProposalStatus) -> bool:
        match self.status:
            case LegacyCheckRunProposalStatus.OPEN:
                match next_:
                    case LegacyCheckRunProposalStatus.RESOLVED | LegacyCheckRunProposalStatus.REOPENED:
                        return True
                return False
            case LegacyCheckRunProposalStatus.IN_REVIEW:
                return next_ == LegacyCheckRunProposalStatus.ARCHIVED
            case LegacyCheckRunProposalStatus.RESOLVED:
                return next_ == LegacyCheckRunProposalStatus.REOPENED or next_ == LegacyCheckRunProposalStatus.ARCHIVED
            case LegacyCheckRunProposalStatus.REOPENED:
                match next_:
                    case LegacyCheckRunProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) * self.null_ratio, 2)

    def copy(self) -> LegacyCheckRunProposal:
        return LegacyCheckRunProposal(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            tags=self.tags,
            expires_at=self.expires_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_check_run_proposal(code: str, name: str) -> LegacyCheckRunProposal:
    """Starts a legacy check run proposal in status open."""
    return LegacyCheckRunProposal(
        code=code,
        name=name,
        null_ratio=0.0,
        reviewer="",
        tags=[],
        expires_at=0,
        dataset_id="",
        status=LegacyCheckRunProposalStatus.OPEN,
    )


class LegacyCheckRunProposalRule(Protocol):
    """A rule a legacy check run proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunProposal) -> list[str]: ...


@dataclass
class LegacyCheckRunProposalNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCheckRunProposal) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCheckRunProposalRequiredReviewerRule:
    message: str

    def check(self, item: LegacyCheckRunProposal) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunProposalDatasetIdLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunProposal) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunProposalValidator:
    """Runs every rule of a legacy check run proposal."""

    rules: list[LegacyCheckRunProposalRule]

    def validate(self, item: LegacyCheckRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCheckRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_proposal_validator() -> LegacyCheckRunProposalValidator:
    return LegacyCheckRunProposalValidator(
        rules=[LegacyCheckRunProposalNullRatioRangeRule(min=1.9, max=2279.0), LegacyCheckRunProposalRequiredReviewerRule(message="legacy check run proposal needs a value"), LegacyCheckRunProposalDatasetIdLengthRule(max_length=80)],
    )


class LegacyCheckRunProposalStore(Protocol):
    """Keeps legacy check run proposals by code."""

    def find(self, code: str) -> LegacyCheckRunProposal | None: ...

    def save(self, item: LegacyCheckRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunProposal]: ...


@dataclass
class MemoryLegacyCheckRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunProposal]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunProposal) -> None:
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

    def list(self) -> list[LegacyCheckRunProposal]:
        out: list[LegacyCheckRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_proposal_store() -> LegacyCheckRunProposalStore:
    return MemoryLegacyCheckRunProposalStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunProposalStore
    entries: dict[str, LegacyCheckRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunProposal]:
        return self.inner.list()


def new_cached_legacy_check_run_proposal_store(
    inner: MemoryLegacyCheckRunProposalStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunProposalStore:
    return CachedLegacyCheckRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunProposalQuery:
    """Selects legacy check run proposals. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunProposal]) -> list[LegacyCheckRunProposal]:
        matched: list[LegacyCheckRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_proposals(
    store: LegacyCheckRunProposalStore,
    query: LegacyCheckRunProposalQuery,
) -> list[LegacyCheckRunProposal]:
    return query.apply(store.list())


class LegacyCheckRunProposalStep(Protocol):
    """One step of the legacy check run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float: ...


@dataclass
class CapLegacyCheckRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyCheckRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCheckRunProposalNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredLegacyCheckRunProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyCheckRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyCheckRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCheckRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyCheckRunProposalEngine:
    """Runs the legacy check run proposal steps in order and keeps a trace of each."""

    steps: list[LegacyCheckRunProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyCheckRunProposal) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCheckRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_check_run_proposal_engine() -> LegacyCheckRunProposalEngine:
    return LegacyCheckRunProposalEngine(
        steps=[CapLegacyCheckRunProposalAdjuster(cap=28716.0), PercentLegacyCheckRunProposalAdjuster(percent=19.8), LegacyCheckRunProposalNullRatioOffsetAdjuster(weight=0.53), TieredLegacyCheckRunProposalAdjuster(bounds=[1101.0, 3453.0], rates=[1.06, 1.08]), MinimumLegacyCheckRunProposalAdjuster(minimum=30.9), RoundingLegacyCheckRunProposalAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=16979.8,
    )


@dataclass
class LegacyCheckRunProposalReport:
    """Totals of legacy check run proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_check_run_proposal_report(
    title: str,
    items: list[LegacyCheckRunProposal],
    clock: Clock,
) -> LegacyCheckRunProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCheckRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCheckRunProposalManager:
    """Moves legacy check run proposals through their life cycle and keeps a journal of what it did."""

    store: LegacyCheckRunProposalStore
    validator: LegacyCheckRunProposalValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCheckRunProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCheckRunProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCheckRunProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_check_run_proposal_manager(
    store: LegacyCheckRunProposalStore,
    clock: Clock,
) -> LegacyCheckRunProposalManager:
    return LegacyCheckRunProposalManager(
        store=store,
        validator=default_legacy_check_run_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_check_run_proposal_engine(),
    )


def legacy_check_run_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85477.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85477.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_check_run_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_legacy_check_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-check-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_check_run_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
