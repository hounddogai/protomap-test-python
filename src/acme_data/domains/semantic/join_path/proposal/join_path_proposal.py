"""Join path proposals: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathProposalStatus(StrEnum):
    """Where a join path proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class JoinPathProposal:
    """The record of a join path proposal and its current status."""

    code: str
    label: str
    archived: bool
    batch_size: int
    tags: list[str]
    duration_minutes: int
    priority: int
    weight: float
    dataset_id: str
    summary: str
    checksum: str
    status: JoinPathProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: JoinPathProposalStatus) -> bool:
        match self.status:
            case JoinPathProposalStatus.IDLE:
                return next_ == JoinPathProposalStatus.DRAINING
            case JoinPathProposalStatus.WARMING:
                match next_:
                    case JoinPathProposalStatus.READY:
                        return True
                return False
            case JoinPathProposalStatus.READY:
                return next_ == JoinPathProposalStatus.DRAINING
            case JoinPathProposalStatus.DRAINING:
                return next_ == JoinPathProposalStatus.STOPPED
        return False

    def move_to(self, next_: JoinPathProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + float(self.duration_minutes), 2)

    def copy(self) -> JoinPathProposal:
        return JoinPathProposal(
            code=self.code,
            label=self.label,
            archived=self.archived,
            batch_size=self.batch_size,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            weight=self.weight,
            dataset_id=self.dataset_id,
            summary=self.summary,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_proposal(code: str, label: str) -> JoinPathProposal:
    """Starts a join path proposal in status idle."""
    return JoinPathProposal(
        code=code,
        label=label,
        archived=False,
        batch_size=0,
        tags=[],
        duration_minutes=0,
        priority=0,
        weight=0.0,
        dataset_id="",
        summary="",
        checksum="",
        status=JoinPathProposalStatus.IDLE,
    )


class JoinPathProposalRule(Protocol):
    """A rule a join path proposal must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathProposal) -> list[str]: ...


@dataclass
class JoinPathProposalRequiredLabelRule:
    message: str

    def check(self, item: JoinPathProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathProposal) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class JoinPathProposalCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathProposalValidator:
    """Runs every rule of a join path proposal."""

    rules: list[JoinPathProposalRule]

    def validate(self, item: JoinPathProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_proposal_validator() -> JoinPathProposalValidator:
    return JoinPathProposalValidator(
        rules=[JoinPathProposalRequiredLabelRule(message="join path proposal needs an entry"), JoinPathProposalBatchSizeRangeRule(min=64, max=64), JoinPathProposalCodePrefixRule(prefix="X")],
    )


class JoinPathProposalStore(Protocol):
    """Keeps join path proposals by code."""

    def find(self, code: str) -> JoinPathProposal | None: ...

    def save(self, item: JoinPathProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathProposal]: ...


@dataclass
class MemoryJoinPathProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathProposal]
    order: list[str]

    def find(self, code: str) -> JoinPathProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathProposal) -> None:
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

    def list(self) -> list[JoinPathProposal]:
        out: list[JoinPathProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_proposal_store() -> JoinPathProposalStore:
    return MemoryJoinPathProposalStore(items={}, order=[])


@dataclass
class CachedJoinPathProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathProposalStore
    entries: dict[str, JoinPathProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathProposal]:
        return self.inner.list()


def new_cached_join_path_proposal_store(
    inner: MemoryJoinPathProposalStore,
    ttl: int,
    clock: Clock,
) -> JoinPathProposalStore:
    return CachedJoinPathProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathProposalQuery:
    """Selects join path proposals. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathProposal]) -> list[JoinPathProposal]:
        matched: list[JoinPathProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_proposals(store: JoinPathProposalStore, query: JoinPathProposalQuery) -> list[JoinPathProposal]:
    return query.apply(store.list())


class JoinPathProposalAdjuster(Protocol):
    """One step of the join path proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathProposal, value: float) -> float: ...


@dataclass
class TieredJoinPathProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentJoinPathProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathProposalBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: JoinPathProposal, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class LabelJoinPathProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: JoinPathProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedJoinPathProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathProposalEngine:
    """Runs the join path proposal steps in order and keeps a trace of each."""

    steps: list[JoinPathProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: JoinPathProposal) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[JoinPathProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_join_path_proposal_engine(flags: Registry) -> JoinPathProposalEngine:
    return JoinPathProposalEngine(
        steps=[TieredJoinPathProposalAdjuster(bounds=[3223.0, 3622.0, 6243.0, 8778.0], rates=[0.97, 1.1, 1.1, 0.86]), PercentJoinPathProposalAdjuster(percent=0.2), JoinPathProposalBatchSizeOffsetAdjuster(weight=1.7), LabelJoinPathProposalAdjuster(factors={"west": 1.39}), FlaggedJoinPathProposalAdjuster(flags=flags, flag="join-path-proposal-tiered", percent=4.4)],
        trace=[],
        floor=4.7,
        ceiling=34429.5,
    )


@dataclass
class JoinPathProposalDesk:
    """Moves join path proposals through their life cycle and keeps a journal of what it did."""

    store: JoinPathProposalStore
    validator: JoinPathProposalValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path proposal {code} not found")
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


def new_join_path_proposal_desk(
    store: JoinPathProposalStore,
    clock: Clock,
    flags: Registry,
) -> JoinPathProposalDesk:
    return JoinPathProposalDesk(
        store=store,
        validator=default_join_path_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_proposal_engine(flags),
    )


def join_path_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def join_path_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_join_path_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_join_path_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
