"""Masking rule milestones: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.batch.retention_batch import RetentionBatch, retention_batch_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class MaskingRuleMilestoneStatus(StrEnum):
    """Where a masking rule milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleMilestone:
    """One masking rule milestone, with what the planners need to act on it."""

    code: str
    title: str
    active: bool
    summary: str
    currency: str
    ratio: float
    status: MaskingRuleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleMilestoneStatus) -> bool:
        match self.status:
            case MaskingRuleMilestoneStatus.NEW:
                match next_:
                    case MaskingRuleMilestoneStatus.DONE | MaskingRuleMilestoneStatus.FAILED:
                        return True
                return False
            case MaskingRuleMilestoneStatus.QUEUED:
                match next_:
                    case MaskingRuleMilestoneStatus.RUNNING:
                        return True
                return False
            case MaskingRuleMilestoneStatus.RUNNING:
                return next_ == MaskingRuleMilestoneStatus.DONE or next_ == MaskingRuleMilestoneStatus.FAILED
            case MaskingRuleMilestoneStatus.DONE:
                return next_ == MaskingRuleMilestoneStatus.FAILED
        return False

    def move_to(self, next_: MaskingRuleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'masking rule milestone'} {self.code}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> MaskingRuleMilestone:
        return MaskingRuleMilestone(
            code=self.code,
            title=self.title,
            active=self.active,
            summary=self.summary,
            currency=self.currency,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_milestone(code: str, title: str) -> MaskingRuleMilestone:
    """Starts a masking rule milestone in status new."""
    return MaskingRuleMilestone(
        code=code,
        title=title,
        active=False,
        summary="",
        currency="",
        ratio=0.0,
        status=MaskingRuleMilestoneStatus.NEW,
    )


class MaskingRuleMilestoneRule(Protocol):
    """A rule a masking rule milestone must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleMilestone) -> list[str]: ...


@dataclass
class MaskingRuleMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleMilestoneRequiredTitleRule:
    message: str

    def check(self, item: MaskingRuleMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleMilestoneRequiredSummaryRule:
    message: str

    def check(self, item: MaskingRuleMilestone) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleMilestoneSummaryLengthRule:
    max_length: int

    def check(self, item: MaskingRuleMilestone) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleMilestoneValidator:
    """Runs every rule of a masking rule milestone."""

    rules: list[MaskingRuleMilestoneRule]

    def validate(self, item: MaskingRuleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_milestone_validator() -> MaskingRuleMilestoneValidator:
    return MaskingRuleMilestoneValidator(
        rules=[MaskingRuleMilestoneCodeLengthRule(max_length=120), MaskingRuleMilestoneRequiredTitleRule(message="masking rule milestone needs an entry"), MaskingRuleMilestoneRequiredSummaryRule(message="masking rule milestone needs a value"), MaskingRuleMilestoneSummaryLengthRule(max_length=3600)],
    )


class MaskingRuleMilestoneStore(Protocol):
    """Keeps masking rule milestones by code."""

    def find(self, code: str) -> MaskingRuleMilestone | None: ...

    def save(self, item: MaskingRuleMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleMilestone]: ...


@dataclass
class MemoryMaskingRuleMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleMilestone]
    order: list[str]

    def find(self, code: str) -> MaskingRuleMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleMilestone) -> None:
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

    def list(self) -> list[MaskingRuleMilestone]:
        out: list[MaskingRuleMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_milestone_store() -> MaskingRuleMilestoneStore:
    return MemoryMaskingRuleMilestoneStore(items={}, order=[])


@dataclass
class CachedMaskingRuleMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleMilestoneStore
    entries: dict[str, MaskingRuleMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleMilestone]:
        return self.inner.list()


def new_cached_masking_rule_milestone_store(
    inner: MemoryMaskingRuleMilestoneStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleMilestoneStore:
    return CachedMaskingRuleMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleMilestoneQuery:
    """Selects masking rule milestones. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleMilestone]) -> list[MaskingRuleMilestone]:
        matched: list[MaskingRuleMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_milestones(
    store: MaskingRuleMilestoneStore,
    query: MaskingRuleMilestoneQuery,
) -> list[MaskingRuleMilestone]:
    return query.apply(store.list())


class MaskingRuleMilestoneModifier(Protocol):
    """One step of the masking rule milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleMilestone, value: float) -> float: ...


@dataclass
class TitleMaskingRuleMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MaskingRuleMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedMaskingRuleMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMaskingRuleMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMaskingRuleMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRuleMilestoneEngine:
    """Runs the masking rule milestone steps in order and keeps a trace of each."""

    steps: list[MaskingRuleMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_milestone_engine(flags: Registry) -> MaskingRuleMilestoneEngine:
    return MaskingRuleMilestoneEngine(
        steps=[TitleMaskingRuleMilestoneAdjuster(factors={"central": 1.05}), FlaggedMaskingRuleMilestoneAdjuster(flags=flags, flag="masking-rule-milestone-weighted", percent=-8.2), CapMaskingRuleMilestoneAdjuster(cap=31709.0), MinimumMaskingRuleMilestoneAdjuster(minimum=5.1)],
        trace=[],
        floor=1.9,
        ceiling=39105.3,
    )


@dataclass
class MaskingRuleMilestoneDesk:
    """Moves masking rule milestones through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleMilestoneStore
    validator: MaskingRuleMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule milestone {code} not found")
        result = self.engine.run(item)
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


def new_masking_rule_milestone_desk(
    store: MaskingRuleMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleMilestoneDesk:
    return MaskingRuleMilestoneDesk(
        store=store,
        validator=default_masking_rule_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_milestone_engine(flags),
    )


def masking_rule_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def masking_rule_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def masking_rule_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72807.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72807.0:
            break
        spent += amount
        accepted += 1
    return accepted


def masking_rule_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_retention_batches_for_milestone(items: list[RetentionBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_masking_rule_milestones_from_batch(items: list[RetentionBatch]) -> list[MaskingRuleMilestone]:
    out: list[MaskingRuleMilestone] = []
    for item in items:
        derived = new_masking_rule_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_masking_rule_milestone(item: MaskingRuleMilestone) -> float:
    return retention_batch_weight(1, True)
