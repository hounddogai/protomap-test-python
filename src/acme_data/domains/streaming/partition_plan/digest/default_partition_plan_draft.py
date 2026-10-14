"""Default partition plan drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultPartitionPlanDraftStatus(StrEnum):
    """Where a default partition plan draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultPartitionPlanDraft:
    """The record of a default partition plan draft and its current status."""

    code: str
    title: str
    floor_value: float
    sequence: int
    null_ratio: float
    cost: float
    segment: str
    amount: float
    visible: bool
    attributes: dict[str, str]
    column: str
    status: DefaultPartitionPlanDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPartitionPlanDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultPartitionPlanDraftStatus) -> bool:
        match self.status:
            case DefaultPartitionPlanDraftStatus.PLANNED:
                return next_ == DefaultPartitionPlanDraftStatus.CANCELLED
            case DefaultPartitionPlanDraftStatus.SCHEDULED:
                return next_ == DefaultPartitionPlanDraftStatus.IN_PROGRESS or next_ == DefaultPartitionPlanDraftStatus.CANCELLED
            case DefaultPartitionPlanDraftStatus.IN_PROGRESS:
                return next_ == DefaultPartitionPlanDraftStatus.COMPLETED
            case DefaultPartitionPlanDraftStatus.COMPLETED:
                match next_:
                    case DefaultPartitionPlanDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultPartitionPlanDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default partition plan draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.cost - self.null_ratio, 2)

    def copy(self) -> DefaultPartitionPlanDraft:
        return DefaultPartitionPlanDraft(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            sequence=self.sequence,
            null_ratio=self.null_ratio,
            cost=self.cost,
            segment=self.segment,
            amount=self.amount,
            visible=self.visible,
            attributes=self.attributes,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_partition_plan_draft(code: str, title: str) -> DefaultPartitionPlanDraft:
    """Starts a default partition plan draft in status planned."""
    return DefaultPartitionPlanDraft(
        code=code,
        title=title,
        floor_value=0.0,
        sequence=0,
        null_ratio=0.0,
        cost=0.0,
        segment="",
        amount=0.0,
        visible=False,
        attributes={},
        column="",
        status=DefaultPartitionPlanDraftStatus.PLANNED,
    )


class DefaultPartitionPlanDraftRule(Protocol):
    """A rule a default partition plan draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPartitionPlanDraft) -> list[str]: ...


@dataclass
class DefaultPartitionPlanDraftRequiredCodeRule:
    message: str

    def check(self, item: DefaultPartitionPlanDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPartitionPlanDraftSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultPartitionPlanDraft) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPartitionPlanDraftRequiredSegmentRule:
    message: str

    def check(self, item: DefaultPartitionPlanDraft) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPartitionPlanDraftValidator:
    """Runs every rule of a default partition plan draft."""

    rules: list[DefaultPartitionPlanDraftRule]

    def validate(self, item: DefaultPartitionPlanDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultPartitionPlanDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPartitionPlanDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_partition_plan_draft_validator() -> DefaultPartitionPlanDraftValidator:
    return DefaultPartitionPlanDraftValidator(
        rules=[DefaultPartitionPlanDraftRequiredCodeRule(message="default partition plan draft needs this field"), DefaultPartitionPlanDraftSegmentLengthRule(max_length=1000), DefaultPartitionPlanDraftRequiredSegmentRule(message="default partition plan draft needs this field")],
    )


class DefaultPartitionPlanDraftStore(Protocol):
    """Keeps default partition plan drafts by code."""

    def find(self, code: str) -> DefaultPartitionPlanDraft | None: ...

    def save(self, item: DefaultPartitionPlanDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPartitionPlanDraft]: ...


@dataclass
class MemoryDefaultPartitionPlanDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPartitionPlanDraft]
    order: list[str]

    def find(self, code: str) -> DefaultPartitionPlanDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPartitionPlanDraft) -> None:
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

    def list(self) -> list[DefaultPartitionPlanDraft]:
        out: list[DefaultPartitionPlanDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_partition_plan_draft_store() -> DefaultPartitionPlanDraftStore:
    return MemoryDefaultPartitionPlanDraftStore(items={}, order=[])


@dataclass
class CachedDefaultPartitionPlanDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPartitionPlanDraftStore
    entries: dict[str, DefaultPartitionPlanDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPartitionPlanDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPartitionPlanDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPartitionPlanDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPartitionPlanDraft]:
        return self.inner.list()


def new_cached_default_partition_plan_draft_store(
    inner: MemoryDefaultPartitionPlanDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultPartitionPlanDraftStore:
    return CachedDefaultPartitionPlanDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPartitionPlanDraftQuery:
    """Selects default partition plan drafts. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPartitionPlanDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPartitionPlanDraft]) -> list[DefaultPartitionPlanDraft]:
        matched: list[DefaultPartitionPlanDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_partition_plan_drafts(
    store: DefaultPartitionPlanDraftStore,
    query: DefaultPartitionPlanDraftQuery,
) -> list[DefaultPartitionPlanDraft]:
    return query.apply(store.list())


class DefaultPartitionPlanDraftAdjuster(Protocol):
    """One step of the default partition plan draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float: ...


@dataclass
class MinimumDefaultPartitionPlanDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultPartitionPlanDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDefaultPartitionPlanDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentDefaultPartitionPlanDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultPartitionPlanDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultPartitionPlanDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultPartitionPlanDraftEngine:
    """Runs the default partition plan draft steps in order and keeps a trace of each."""

    steps: list[DefaultPartitionPlanDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultPartitionPlanDraft) -> float:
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

    def evaluate_all(self, items: list[DefaultPartitionPlanDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_partition_plan_draft_engine(flags: Registry) -> DefaultPartitionPlanDraftEngine:
    return DefaultPartitionPlanDraftEngine(
        steps=[MinimumDefaultPartitionPlanDraftAdjuster(minimum=26.4), CapDefaultPartitionPlanDraftAdjuster(cap=26999.0), TieredDefaultPartitionPlanDraftAdjuster(bounds=[6214.0, 9006.0], rates=[0.93, 1.15]), SegmentDefaultPartitionPlanDraftAdjuster(factors={"central": 1.34, "east": 0.98, "online": 0.9}), FlaggedDefaultPartitionPlanDraftAdjuster(flags=flags, flag="default-partition-plan-draft-legacy", percent=-6.4)],
        trace=[],
        floor=0.8,
        ceiling=48919.2,
    )


@dataclass
class DefaultPartitionPlanDraftWorkflow:
    """Moves default partition plan drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultPartitionPlanDraftStore
    validator: DefaultPartitionPlanDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultPartitionPlanDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultPartitionPlanDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultPartitionPlanDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan draft {code} not found")
        result = self.engine.compute(item)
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


def new_default_partition_plan_draft_workflow(
    store: DefaultPartitionPlanDraftStore,
    clock: Clock,
    flags: Registry,
) -> DefaultPartitionPlanDraftWorkflow:
    return DefaultPartitionPlanDraftWorkflow(
        store=store,
        validator=default_default_partition_plan_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_partition_plan_draft_engine(flags),
    )


def default_partition_plan_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_partition_plan_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_default_partition_plan_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-partition-plan-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_partition_plan_draft_code(code: str) -> str:
    """Puts a default partition plan draft code in its canonical DPPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPPD-"):
        return clean
    return f"DPPD-{clean.replace(' ', '-')}"
