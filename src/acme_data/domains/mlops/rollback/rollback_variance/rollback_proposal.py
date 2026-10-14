"""Rollback proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.notice.feature_view_audit import FeatureViewAudit
from acme_data.domains.mlops.feature_view.notice.feature_view_notice import classify_feature_view_notice
from acme_data.domains.mlops.training_run.manifests.training_run_threshold import (
    TrainingRunThreshold,
    training_run_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackProposalStatus(StrEnum):
    """Where a rollback proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackProposal:
    """One rollback proposal, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    timezone: str
    sequence: int
    source: str
    category: str
    owner_team: str
    status: RollbackProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackProposalStatus) -> bool:
        match self.status:
            case RollbackProposalStatus.DRAFT:
                return next_ == RollbackProposalStatus.SUSPENDED or next_ == RollbackProposalStatus.CLOSED
            case RollbackProposalStatus.PENDING:
                return next_ == RollbackProposalStatus.ACTIVE
            case RollbackProposalStatus.ACTIVE:
                match next_:
                    case RollbackProposalStatus.SUSPENDED | RollbackProposalStatus.CLOSED:
                        return True
                return False
            case RollbackProposalStatus.SUSPENDED:
                return next_ == RollbackProposalStatus.CLOSED
        return False

    def move_to(self, next_: RollbackProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.ends_at) * float(self.sequence), 2)

    def copy(self) -> RollbackProposal:
        return RollbackProposal(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            timezone=self.timezone,
            sequence=self.sequence,
            source=self.source,
            category=self.category,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rollback_proposal(code: str, title: str) -> RollbackProposal:
    """Starts a rollback proposal in status draft."""
    return RollbackProposal(
        code=code,
        title=title,
        ends_at=0,
        timezone="",
        sequence=0,
        source="",
        category="",
        owner_team="",
        status=RollbackProposalStatus.DRAFT,
    )


class RollbackProposalRule(Protocol):
    """A rule a rollback proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollbackProposal) -> list[str]: ...


@dataclass
class RollbackProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RollbackProposal) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class RollbackProposalSourceLengthRule:
    max_length: int

    def check(self, item: RollbackProposal) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackProposalCodePrefixRule:
    prefix: str

    def check(self, item: RollbackProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackProposalValidator:
    """Runs every rule of a rollback proposal."""

    rules: list[RollbackProposalRule]

    def validate(self, item: RollbackProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_proposal_validator() -> RollbackProposalValidator:
    return RollbackProposalValidator(
        rules=[RollbackProposalSequenceRangeRule(min=32, max=120), RollbackProposalSourceLengthRule(max_length=86400), RollbackProposalCodePrefixRule(prefix="X")],
    )


class RollbackProposalStore(Protocol):
    """Keeps rollback proposals by code."""

    def find(self, code: str) -> RollbackProposal | None: ...

    def save(self, item: RollbackProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackProposal]: ...


@dataclass
class MemoryRollbackProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackProposal]
    order: list[str]

    def find(self, code: str) -> RollbackProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackProposal) -> None:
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

    def list(self) -> list[RollbackProposal]:
        out: list[RollbackProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_proposal_store() -> RollbackProposalStore:
    return MemoryRollbackProposalStore(items={}, order=[])


@dataclass
class CachedRollbackProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackProposalStore
    entries: dict[str, RollbackProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackProposal]:
        return self.inner.list()


def new_cached_rollback_proposal_store(
    inner: MemoryRollbackProposalStore,
    ttl: int,
    clock: Clock,
) -> RollbackProposalStore:
    return CachedRollbackProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackProposalQuery:
    """Selects rollback proposals. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackProposal) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackProposal]) -> list[RollbackProposal]:
        matched: list[RollbackProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_proposals(store: RollbackProposalStore, query: RollbackProposalQuery) -> list[RollbackProposal]:
    return query.apply(store.list())


class RollbackProposalModifier(Protocol):
    """One step of the rollback proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackProposal, value: float) -> float: ...


@dataclass
class PercentRollbackProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollbackProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackProposalEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RollbackProposal, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumRollbackProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollbackProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollbackProposalEngine:
    """Runs the rollback proposal steps in order and keeps a trace of each."""

    steps: list[RollbackProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackProposal) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RollbackProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_proposal_engine(flags: Registry) -> RollbackProposalEngine:
    return RollbackProposalEngine(
        steps=[PercentRollbackProposalAdjuster(percent=-24.9), FlaggedRollbackProposalAdjuster(flags=flags, flag="rollback-proposal-primary", percent=-4.3), RollbackProposalEndsAtOffsetAdjuster(weight=0.75), MinimumRollbackProposalAdjuster(minimum=44.1), RoundingRollbackProposalAdjuster(step=0.25)],
        trace=[],
        floor=0.8,
        ceiling=23344.4,
    )


@dataclass
class RollbackProposalView:
    """How screens and exports show a rollback proposal."""

    code: str
    title: str
    ends_at: str
    timezone: str
    sequence: str
    source: str
    category: str
    owner_team_text: str
    status_label: str


def to_rollback_proposal_view(item: RollbackProposal) -> RollbackProposalView:
    return RollbackProposalView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        timezone=item.timezone,
        sequence=str(item.sequence),
        source=item.source,
        category=item.category,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_proposal_views(items: list[RollbackProposal]) -> list[RollbackProposalView]:
    views: list[RollbackProposalView] = []
    for item in items:
        views.append(to_rollback_proposal_view(item))
    return views


def sum_rollback_proposal_view(view: RollbackProposalView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_sequence = int(view.sequence)
    return float(parsed_ends_at) + float(parsed_sequence)


@dataclass
class RollbackProposalReport:
    """Totals of rollback proposals by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rollback_proposal_report(
    title: str,
    items: list[RollbackProposal],
    clock: Clock,
) -> RollbackProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollbackProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackProposalWorkflow:
    """Moves rollback proposals through their life cycle and keeps a journal of what it did."""

    store: RollbackProposalStore
    validator: RollbackProposalValidator
    clock: Clock
    journal: list[str]
    engine: RollbackProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback proposal {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rollback_proposal_workflow(
    store: RollbackProposalStore,
    clock: Clock,
    flags: Registry,
) -> RollbackProposalWorkflow:
    return RollbackProposalWorkflow(
        store=store,
        validator=default_rollback_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_proposal_engine(flags),
    )


def rollback_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_rollback_proposal_code(code: str) -> str:
    """Puts a rollback proposal code in its canonical RP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RP-"):
        return clean
    return f"RP-{clean.replace(' ', '-')}"


def rollback_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48597.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_feature_view_audits_for_proposal(items: list[FeatureViewAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rollback_proposals_from_audit(items: list[FeatureViewAudit]) -> list[RollbackProposal]:
    out: list[RollbackProposal] = []
    for item in items:
        derived = new_rollback_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_rollback_proposal(item: RollbackProposal) -> str:
    return classify_feature_view_notice(item.adjusted_volume())


def summarize_training_run_thresholds_for_proposal(items: list[TrainingRunThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rollback_proposals_from_threshold(items: list[TrainingRunThreshold]) -> list[RollbackProposal]:
    out: list[RollbackProposal] = []
    for item in items:
        derived = new_rollback_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_rollback_proposal(item: RollbackProposal) -> float:
    return training_run_threshold_weight(9, True)
