"""Exposure proposals: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ExposureProposalStatus(StrEnum):
    """Where a exposure proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExposureProposal:
    """A exposure proposal as the exposure team keeps it."""

    code: str
    label: str
    revision: int
    title: str
    created_at: int
    approved: bool
    capacity: int
    status: ExposureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExposureProposalStatus) -> bool:
        match self.status:
            case ExposureProposalStatus.IDLE:
                match next_:
                    case ExposureProposalStatus.WARMING | ExposureProposalStatus.STOPPED:
                        return True
                return False
            case ExposureProposalStatus.WARMING:
                return next_ == ExposureProposalStatus.READY
            case ExposureProposalStatus.READY:
                return next_ == ExposureProposalStatus.DRAINING
            case ExposureProposalStatus.DRAINING:
                match next_:
                    case ExposureProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'exposure proposal'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.revision) + float(self.created_at), 2)

    def copy(self) -> ExposureProposal:
        return ExposureProposal(
            code=self.code,
            label=self.label,
            revision=self.revision,
            title=self.title,
            created_at=self.created_at,
            approved=self.approved,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_exposure_proposal(code: str, label: str) -> ExposureProposal:
    """Starts a exposure proposal in status idle."""
    return ExposureProposal(
        code=code,
        label=label,
        revision=0,
        title="",
        created_at=0,
        approved=False,
        capacity=0,
        status=ExposureProposalStatus.IDLE,
    )


class ExposureProposalRule(Protocol):
    """A rule a exposure proposal must pass. Check returns its problems, or none."""

    def check(self, item: ExposureProposal) -> list[str]: ...


@dataclass
class ExposureProposalCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureProposal) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureProposalCodePrefixRule:
    prefix: str

    def check(self, item: ExposureProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureProposalLabelLengthRule:
    max_length: int

    def check(self, item: ExposureProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ExposureProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ExposureProposalValidator:
    """Runs every rule of a exposure proposal."""

    rules: list[ExposureProposalRule]

    def validate(self, item: ExposureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_proposal_validator() -> ExposureProposalValidator:
    return ExposureProposalValidator(
        rules=[ExposureProposalCreatedAtRangeRule(min=80, max=120), ExposureProposalCodePrefixRule(prefix="OPS"), ExposureProposalLabelLengthRule(max_length=120), ExposureProposalAllowedTitleRule(allowed=["seasonal", "lenient"])],
    )


class ExposureProposalStore(Protocol):
    """Keeps exposure proposals by code."""

    def find(self, code: str) -> ExposureProposal | None: ...

    def save(self, item: ExposureProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureProposal]: ...


@dataclass
class MemoryExposureProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureProposal]
    order: list[str]

    def find(self, code: str) -> ExposureProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureProposal) -> None:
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

    def list(self) -> list[ExposureProposal]:
        out: list[ExposureProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_proposal_store() -> ExposureProposalStore:
    return MemoryExposureProposalStore(items={}, order=[])


@dataclass
class CachedExposureProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureProposalStore
    entries: dict[str, ExposureProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureProposal]:
        return self.inner.list()


def new_cached_exposure_proposal_store(
    inner: MemoryExposureProposalStore,
    ttl: int,
    clock: Clock,
) -> ExposureProposalStore:
    return CachedExposureProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureProposalQuery:
    """Selects exposure proposals. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureProposal]) -> list[ExposureProposal]:
        matched: list[ExposureProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_proposals(store: ExposureProposalStore, query: ExposureProposalQuery) -> list[ExposureProposal]:
    return query.apply(store.list())


class ExposureProposalModifier(Protocol):
    """One step of the exposure proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureProposal, value: float) -> float: ...


@dataclass
class PercentExposureProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExposureProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExposureProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureProposalRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ExposureProposal, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ExposureProposalEngine:
    """Runs the exposure proposal steps in order and keeps a trace of each."""

    steps: list[ExposureProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposureProposal) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_proposal_engine() -> ExposureProposalEngine:
    return ExposureProposalEngine(
        steps=[PercentExposureProposalAdjuster(percent=-14.0), RoundingExposureProposalAdjuster(step=0.1), CapExposureProposalAdjuster(cap=25637.0), ExposureProposalRevisionOffsetAdjuster(weight=1.52)],
        trace=[],
        floor=2.8,
        ceiling=15738.3,
    )


@dataclass
class ExposureProposalDesk:
    """Moves exposure proposals through their life cycle and keeps a journal of what it did."""

    store: ExposureProposalStore
    validator: ExposureProposalValidator
    clock: Clock
    journal: list[str]
    engine: ExposureProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_exposure_proposal_desk(store: ExposureProposalStore, clock: Clock) -> ExposureProposalDesk:
    return ExposureProposalDesk(
        store=store,
        validator=default_exposure_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_proposal_engine(),
    )


def normalize_exposure_proposal_code(code: str) -> str:
    """Puts a exposure proposal code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def merge_exposure_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def exposure_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
