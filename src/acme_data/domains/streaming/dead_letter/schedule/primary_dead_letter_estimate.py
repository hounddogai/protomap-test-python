"""Primary dead letter estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryDeadLetterEstimateStatus(StrEnum):
    """Where a primary dead letter estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryDeadLetterEstimate:
    """The record of a primary dead letter estimate and its current status."""

    code: str
    name: str
    sample_rate: float
    channel: str
    active: bool
    expires_at: int
    status: PrimaryDeadLetterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeadLetterEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeadLetterEstimateStatus) -> bool:
        match self.status:
            case PrimaryDeadLetterEstimateStatus.REQUESTED:
                return next_ == PrimaryDeadLetterEstimateStatus.REVOKED
            case PrimaryDeadLetterEstimateStatus.GRANTED:
                match next_:
                    case PrimaryDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
            case PrimaryDeadLetterEstimateStatus.REVOKED:
                match next_:
                    case PrimaryDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDeadLetterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dead letter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'primary dead letter estimate'} {self.code}"

    def effective_value(self) -> float:
        return round(self.sample_rate * float(self.expires_at), 2)

    def copy(self) -> PrimaryDeadLetterEstimate:
        return PrimaryDeadLetterEstimate(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            channel=self.channel,
            active=self.active,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_dead_letter_estimate(code: str, name: str) -> PrimaryDeadLetterEstimate:
    """Starts a primary dead letter estimate in status requested."""
    return PrimaryDeadLetterEstimate(
        code=code,
        name=name,
        sample_rate=0.0,
        channel="",
        active=False,
        expires_at=0,
        status=PrimaryDeadLetterEstimateStatus.REQUESTED,
    )


class PrimaryDeadLetterEstimateRule(Protocol):
    """A rule a primary dead letter estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]: ...


@dataclass
class PrimaryDeadLetterEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryDeadLetterEstimateRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeadLetterEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class PrimaryDeadLetterEstimateRequiredNameRule:
    message: str

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeadLetterEstimateExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDeadLetterEstimateValidator:
    """Runs every rule of a primary dead letter estimate."""

    rules: list[PrimaryDeadLetterEstimateRule]

    def validate(self, item: PrimaryDeadLetterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDeadLetterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDeadLetterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dead_letter_estimate_validator() -> PrimaryDeadLetterEstimateValidator:
    return PrimaryDeadLetterEstimateValidator(
        rules=[PrimaryDeadLetterEstimateSampleRateRangeRule(min=9.9, max=2524.9), PrimaryDeadLetterEstimateRequiredCodeRule(message="primary dead letter estimate needs an entry"), PrimaryDeadLetterEstimateAllowedCodeRule(allowed=[]), PrimaryDeadLetterEstimateRequiredNameRule(message="primary dead letter estimate needs this field"), PrimaryDeadLetterEstimateExpiresAtRangeRule(min=16, max=1000)],
    )


class PrimaryDeadLetterEstimateStore(Protocol):
    """Keeps primary dead letter estimates by code."""

    def find(self, code: str) -> PrimaryDeadLetterEstimate | None: ...

    def save(self, item: PrimaryDeadLetterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDeadLetterEstimate]: ...


@dataclass
class MemoryPrimaryDeadLetterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDeadLetterEstimate]
    order: list[str]

    def find(self, code: str) -> PrimaryDeadLetterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDeadLetterEstimate) -> None:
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

    def list(self) -> list[PrimaryDeadLetterEstimate]:
        out: list[PrimaryDeadLetterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dead_letter_estimate_store() -> PrimaryDeadLetterEstimateStore:
    return MemoryPrimaryDeadLetterEstimateStore(items={}, order=[])


@dataclass
class CachedPrimaryDeadLetterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDeadLetterEstimateStore
    entries: dict[str, PrimaryDeadLetterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDeadLetterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDeadLetterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDeadLetterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDeadLetterEstimate]:
        return self.inner.list()


def new_cached_primary_dead_letter_estimate_store(
    inner: MemoryPrimaryDeadLetterEstimateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDeadLetterEstimateStore:
    return CachedPrimaryDeadLetterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDeadLetterEstimateQuery:
    """Selects primary dead letter estimates. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDeadLetterEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDeadLetterEstimate]) -> list[PrimaryDeadLetterEstimate]:
        matched: list[PrimaryDeadLetterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dead_letter_estimates(
    store: PrimaryDeadLetterEstimateStore,
    query: PrimaryDeadLetterEstimateQuery,
) -> list[PrimaryDeadLetterEstimate]:
    return query.apply(store.list())


class PrimaryDeadLetterEstimateAdjuster(Protocol):
    """One step of the primary dead letter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDeadLetterEstimate, value: float) -> float: ...


@dataclass
class TieredPrimaryDeadLetterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDeadLetterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryDeadLetterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryDeadLetterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryDeadLetterEstimateExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PrimaryDeadLetterEstimate, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PrimaryDeadLetterEstimateEngine:
    """Runs the primary dead letter estimate steps in order and keeps a trace of each."""

    steps: list[PrimaryDeadLetterEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryDeadLetterEstimate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[PrimaryDeadLetterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_dead_letter_estimate_engine() -> PrimaryDeadLetterEstimateEngine:
    return PrimaryDeadLetterEstimateEngine(
        steps=[TieredPrimaryDeadLetterEstimateAdjuster(bounds=[5791.0, 8619.0], rates=[1.08, 0.85]), RoundingPrimaryDeadLetterEstimateAdjuster(step=0.5), PrimaryDeadLetterEstimateExpiresAtOffsetAdjuster(weight=0.55)],
        trace=[],
        floor=0.3,
        ceiling=89195.4,
    )


@dataclass
class PrimaryDeadLetterEstimateView:
    """How screens and exports show a primary dead letter estimate."""

    code_text: str
    name: str
    sample_rate_text: str
    channel: str
    active: str
    expires_at_text: str
    status_label: str


def to_primary_dead_letter_estimate_view(item: PrimaryDeadLetterEstimate) -> PrimaryDeadLetterEstimateView:
    return PrimaryDeadLetterEstimateView(
        code_text=item.code,
        name=item.name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        channel=truncate(item.channel, 40),
        active=f"{item.active}",
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_dead_letter_estimate_views(
    items: list[PrimaryDeadLetterEstimate],
) -> list[PrimaryDeadLetterEstimateView]:
    views: list[PrimaryDeadLetterEstimateView] = []
    for item in items:
        views.append(to_primary_dead_letter_estimate_view(item))
    return views


def sum_primary_dead_letter_estimate_view(view: PrimaryDeadLetterEstimateView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_sample_rate + float(parsed_expires_at)


@dataclass
class PrimaryDeadLetterEstimateCoordinator:
    """Moves primary dead letter estimates through their life cycle and keeps a journal of what it did."""

    store: PrimaryDeadLetterEstimateStore
    validator: PrimaryDeadLetterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDeadLetterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dead letter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDeadLetterEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dead letter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDeadLetterEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dead letter estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_dead_letter_estimate_coordinator(
    store: PrimaryDeadLetterEstimateStore,
    clock: Clock,
) -> PrimaryDeadLetterEstimateCoordinator:
    return PrimaryDeadLetterEstimateCoordinator(
        store=store,
        validator=default_primary_dead_letter_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_dead_letter_estimate_engine(),
    )


def primary_dead_letter_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_primary_dead_letter_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_dead_letter_estimate_code(code: str) -> str:
    """Puts a primary dead letter estimate code in its canonical PDLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDLE-"):
        return clean
    return f"PDLE-{clean.replace(' ', '-')}"


def primary_dead_letter_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
