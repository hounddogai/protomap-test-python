"""Evaluation digests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class EvaluationDigestStatus(StrEnum):
    """Where a evaluation digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationDigest:
    """The record of a evaluation digest and its current status."""

    code: str
    title: str
    created_at: int
    partition: str
    starts_at: int
    ceiling: float
    rate: float
    grace_days: int
    status: EvaluationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationDigestStatus) -> bool:
        match self.status:
            case EvaluationDigestStatus.PLANNED:
                match next_:
                    case EvaluationDigestStatus.IN_PROGRESS | EvaluationDigestStatus.COMPLETED:
                        return True
                return False
            case EvaluationDigestStatus.SCHEDULED:
                return next_ == EvaluationDigestStatus.IN_PROGRESS or next_ == EvaluationDigestStatus.COMPLETED
            case EvaluationDigestStatus.IN_PROGRESS:
                return next_ == EvaluationDigestStatus.COMPLETED or next_ == EvaluationDigestStatus.CANCELLED
            case EvaluationDigestStatus.COMPLETED:
                match next_:
                    case EvaluationDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'evaluation digest'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.rate + float(self.starts_at), 2)

    def copy(self) -> EvaluationDigest:
        return EvaluationDigest(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            partition=self.partition,
            starts_at=self.starts_at,
            ceiling=self.ceiling,
            rate=self.rate,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_digest(code: str, title: str) -> EvaluationDigest:
    """Starts a evaluation digest in status planned."""
    return EvaluationDigest(
        code=code,
        title=title,
        created_at=0,
        partition="",
        starts_at=0,
        ceiling=0.0,
        rate=0.0,
        grace_days=0,
        status=EvaluationDigestStatus.PLANNED,
    )


class EvaluationDigestRule(Protocol):
    """A rule a evaluation digest must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationDigest) -> list[str]: ...


@dataclass
class EvaluationDigestCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationDigestRequiredCodeRule:
    message: str

    def check(self, item: EvaluationDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationDigest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class EvaluationDigestTitleLengthRule:
    max_length: int

    def check(self, item: EvaluationDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationDigestCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationDigestValidator:
    """Runs every rule of a evaluation digest."""

    rules: list[EvaluationDigestRule]

    def validate(self, item: EvaluationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_digest_validator() -> EvaluationDigestValidator:
    return EvaluationDigestValidator(
        rules=[EvaluationDigestCodeLengthRule(max_length=80), EvaluationDigestRequiredCodeRule(message="evaluation digest needs an entry"), EvaluationDigestRateRangeRule(min=0.0, max=2824.4), EvaluationDigestTitleLengthRule(max_length=255), EvaluationDigestCodePrefixRule(prefix="ACM")],
    )


class EvaluationDigestStore(Protocol):
    """Keeps evaluation digests by code."""

    def find(self, code: str) -> EvaluationDigest | None: ...

    def save(self, item: EvaluationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationDigest]: ...


@dataclass
class MemoryEvaluationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationDigest]
    order: list[str]

    def find(self, code: str) -> EvaluationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationDigest) -> None:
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

    def list(self) -> list[EvaluationDigest]:
        out: list[EvaluationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_digest_store() -> EvaluationDigestStore:
    return MemoryEvaluationDigestStore(items={}, order=[])


@dataclass
class CachedEvaluationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationDigestStore
    entries: dict[str, EvaluationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationDigest]:
        return self.inner.list()


def new_cached_evaluation_digest_store(
    inner: MemoryEvaluationDigestStore,
    ttl: int,
    clock: Clock,
) -> EvaluationDigestStore:
    return CachedEvaluationDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationDigestQuery:
    """Selects evaluation digests. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationDigest]) -> list[EvaluationDigest]:
        matched: list[EvaluationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_digests(store: EvaluationDigestStore, query: EvaluationDigestQuery) -> list[EvaluationDigest]:
    return query.apply(store.list())


class EvaluationDigestAdjuster(Protocol):
    """One step of the evaluation digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationDigest, value: float) -> float: ...


@dataclass
class CapEvaluationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingEvaluationDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleEvaluationDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: EvaluationDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumEvaluationDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class EvaluationDigestEngine:
    """Runs the evaluation digest steps in order and keeps a trace of each."""

    steps: list[EvaluationDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationDigest) -> float:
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

    def evaluate_all(self, items: list[EvaluationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_digest_engine() -> EvaluationDigestEngine:
    return EvaluationDigestEngine(
        steps=[CapEvaluationDigestAdjuster(cap=4994.0), RoundingEvaluationDigestAdjuster(step=0.5), TitleEvaluationDigestAdjuster(factors={"south": 1.11, "retail": 1.02}), MinimumEvaluationDigestAdjuster(minimum=17.1)],
        trace=[],
        floor=1.2,
        ceiling=85992.2,
    )


@dataclass
class EvaluationDigestView:
    """How screens and exports show a evaluation digest."""

    code: str
    title: str
    created_at: str
    partition_text: str
    starts_at: str
    ceiling: str
    rate: str
    grace_days: str
    status_label: str


def to_evaluation_digest_view(item: EvaluationDigest) -> EvaluationDigestView:
    return EvaluationDigestView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        partition_text=item.partition,
        starts_at=str(item.starts_at),
        ceiling=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_digest_views(items: list[EvaluationDigest]) -> list[EvaluationDigestView]:
    views: list[EvaluationDigestView] = []
    for item in items:
        views.append(to_evaluation_digest_view(item))
    return views


def sum_evaluation_digest_view(view: EvaluationDigestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_starts_at = int(view.starts_at)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_created_at) + float(parsed_starts_at) + parsed_ceiling


@dataclass
class EvaluationDigestWorkflow:
    """Moves evaluation digests through their life cycle and keeps a journal of what it did."""

    store: EvaluationDigestStore
    validator: EvaluationDigestValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation digest {code} not found")
        result = self.engine.compute(item)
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


def new_evaluation_digest_workflow(store: EvaluationDigestStore, clock: Clock) -> EvaluationDigestWorkflow:
    return EvaluationDigestWorkflow(
        store=store,
        validator=default_evaluation_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_digest_engine(),
    )


def normalize_evaluation_digest_code(code: str) -> str:
    """Puts a evaluation digest code in its canonical ED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ED-"):
        return clean
    return f"ED-{clean.replace(' ', '-')}"


def evaluation_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_evaluation_digest(score: float) -> str:
    """Names the band a evaluation digest score falls in."""
    if score < 7.9:
        return "low"
    if score < 69.9:
        return "high"
    if score < 71.6:
        return "minimal"
    return "elevated"


def merge_evaluation_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
