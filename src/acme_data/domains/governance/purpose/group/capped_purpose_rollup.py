"""Capped purpose rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedPurposeRollupStatus(StrEnum):
    """Where a capped purpose rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedPurposeRollup:
    """The record of a capped purpose rollup and its current status."""

    code: str
    label: str
    approved: bool
    channel: str
    contact_email: str
    score: float
    status: CappedPurposeRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPurposeRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedPurposeRollupStatus) -> bool:
        match self.status:
            case CappedPurposeRollupStatus.PLANNED:
                return next_ == CappedPurposeRollupStatus.IN_PROGRESS
            case CappedPurposeRollupStatus.SCHEDULED:
                match next_:
                    case CappedPurposeRollupStatus.IN_PROGRESS | CappedPurposeRollupStatus.CANCELLED:
                        return True
                return False
            case CappedPurposeRollupStatus.IN_PROGRESS:
                match next_:
                    case CappedPurposeRollupStatus.COMPLETED | CappedPurposeRollupStatus.CANCELLED:
                        return True
                return False
            case CappedPurposeRollupStatus.COMPLETED:
                return next_ == CappedPurposeRollupStatus.CANCELLED
        return False

    def move_to(self, next_: CappedPurposeRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped purpose rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped purpose rollup'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedPurposeRollup:
        return CappedPurposeRollup(
            code=self.code,
            label=self.label,
            approved=self.approved,
            channel=self.channel,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_purpose_rollup(code: str, label: str) -> CappedPurposeRollup:
    """Starts a capped purpose rollup in status planned."""
    return CappedPurposeRollup(
        code=code,
        label=label,
        approved=False,
        channel="",
        contact_email="",
        score=0.0,
        status=CappedPurposeRollupStatus.PLANNED,
    )


class CappedPurposeRollupRule(Protocol):
    """A rule a capped purpose rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedPurposeRollup) -> list[str]: ...


@dataclass
class CappedPurposeRollupChannelLengthRule:
    max_length: int

    def check(self, item: CappedPurposeRollup) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeRollupRequiredContactEmailRule:
    message: str

    def check(self, item: CappedPurposeRollup) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedPurposeRollup) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPurposeRollupAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: CappedPurposeRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is too long"]
        return []


@dataclass
class CappedPurposeRollupValidator:
    """Runs every rule of a capped purpose rollup."""

    rules: list[CappedPurposeRollupRule]

    def validate(self, item: CappedPurposeRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPurposeRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPurposeRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_purpose_rollup_validator() -> CappedPurposeRollupValidator:
    return CappedPurposeRollupValidator(
        rules=[CappedPurposeRollupChannelLengthRule(max_length=1000), CappedPurposeRollupRequiredContactEmailRule(message="capped purpose rollup needs this field"), CappedPurposeRollupScoreRangeRule(min=8.9, max=1212.2), CappedPurposeRollupAllowedContactEmailRule(allowed=["capped", "tiered"])],
    )


class CappedPurposeRollupStore(Protocol):
    """Keeps capped purpose rollups by code."""

    def find(self, code: str) -> CappedPurposeRollup | None: ...

    def save(self, item: CappedPurposeRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPurposeRollup]: ...


@dataclass
class MemoryCappedPurposeRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPurposeRollup]
    order: list[str]

    def find(self, code: str) -> CappedPurposeRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPurposeRollup) -> None:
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

    def list(self) -> list[CappedPurposeRollup]:
        out: list[CappedPurposeRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_purpose_rollup_store() -> CappedPurposeRollupStore:
    return MemoryCappedPurposeRollupStore(items={}, order=[])


@dataclass
class CachedCappedPurposeRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPurposeRollupStore
    entries: dict[str, CappedPurposeRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPurposeRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPurposeRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPurposeRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPurposeRollup]:
        return self.inner.list()


def new_cached_capped_purpose_rollup_store(
    inner: MemoryCappedPurposeRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedPurposeRollupStore:
    return CachedCappedPurposeRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPurposeRollupQuery:
    """Selects capped purpose rollups. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPurposeRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPurposeRollup]) -> list[CappedPurposeRollup]:
        matched: list[CappedPurposeRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_purpose_rollups(
    store: CappedPurposeRollupStore,
    query: CappedPurposeRollupQuery,
) -> list[CappedPurposeRollup]:
    return query.apply(store.list())


class CappedPurposeRollupModifier(Protocol):
    """One step of the capped purpose rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPurposeRollup, value: float) -> float: ...


@dataclass
class TieredCappedPurposeRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedPurposeRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedPurposeRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedPurposeRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedPurposeRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedPurposeRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedPurposeRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedPurposeRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedPurposeRollupEngine:
    """Runs the capped purpose rollup steps in order and keeps a trace of each."""

    steps: list[CappedPurposeRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedPurposeRollup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CappedPurposeRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_purpose_rollup_engine(flags: Registry) -> CappedPurposeRollupEngine:
    return CappedPurposeRollupEngine(
        steps=[TieredCappedPurposeRollupAdjuster(bounds=[3184.0, 5879.0], rates=[0.89, 1.15]), FlaggedCappedPurposeRollupAdjuster(flags=flags, flag="capped-purpose-rollup-adaptive", percent=-3.9), PercentCappedPurposeRollupAdjuster(percent=-5.7), MinimumCappedPurposeRollupAdjuster(minimum=23.5)],
        trace=[],
        floor=4.7,
        ceiling=41606.7,
    )


@dataclass
class CappedPurposeRollupService:
    """Moves capped purpose rollups through their life cycle and keeps a journal of what it did."""

    store: CappedPurposeRollupStore
    validator: CappedPurposeRollupValidator
    clock: Clock
    journal: list[str]
    engine: CappedPurposeRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPurposeRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPurposeRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose rollup {code} not found")
        result = self.engine.price(item)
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


def new_capped_purpose_rollup_service(
    store: CappedPurposeRollupStore,
    clock: Clock,
    flags: Registry,
) -> CappedPurposeRollupService:
    return CappedPurposeRollupService(
        store=store,
        validator=default_capped_purpose_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_purpose_rollup_engine(flags),
    )


def normalize_capped_purpose_rollup_code(code: str) -> str:
    """Puts a capped purpose rollup code in its canonical CPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CPR-"):
        return clean
    return f"CPR-{clean.replace(' ', '-')}"


def capped_purpose_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_capped_purpose_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_capped_purpose_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-purpose-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
