"""Lenient certification adjustments: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.lenient_term_notice.tiered_glossary_term_exception import (
    TieredGlossaryTermException,
    tiered_glossary_term_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class LenientCertificationAdjustmentStatus(StrEnum):
    """Where a lenient certification adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCertificationAdjustment:
    """The record of a lenient certification adjustment and its current status."""

    code: str
    name: str
    capacity: int
    channel: str
    contact_email: str
    status: LenientCertificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationAdjustmentStatus) -> bool:
        match self.status:
            case LenientCertificationAdjustmentStatus.CREATED:
                return next_ == LenientCertificationAdjustmentStatus.PUBLISHED or next_ == LenientCertificationAdjustmentStatus.RETIRED
            case LenientCertificationAdjustmentStatus.VALIDATED:
                return next_ == LenientCertificationAdjustmentStatus.PUBLISHED
            case LenientCertificationAdjustmentStatus.PUBLISHED:
                return next_ == LenientCertificationAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: LenientCertificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> LenientCertificationAdjustment:
        return LenientCertificationAdjustment(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            channel=self.channel,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_certification_adjustment(code: str, name: str) -> LenientCertificationAdjustment:
    """Starts a lenient certification adjustment in status created."""
    return LenientCertificationAdjustment(
        code=code,
        name=name,
        capacity=0,
        channel="",
        contact_email="",
        status=LenientCertificationAdjustmentStatus.CREATED,
    )


class LenientCertificationAdjustmentRule(Protocol):
    """A rule a lenient certification adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationAdjustment) -> list[str]: ...


@dataclass
class LenientCertificationAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: LenientCertificationAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: LenientCertificationAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationAdjustmentContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientCertificationAdjustment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationAdjustmentChannelLengthRule:
    max_length: int

    def check(self, item: LenientCertificationAdjustment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCertificationAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientCertificationAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCertificationAdjustmentValidator:
    """Runs every rule of a lenient certification adjustment."""

    rules: list[LenientCertificationAdjustmentRule]

    def validate(self, item: LenientCertificationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCertificationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_adjustment_validator() -> LenientCertificationAdjustmentValidator:
    return LenientCertificationAdjustmentValidator(
        rules=[LenientCertificationAdjustmentRequiredCodeRule(message="lenient certification adjustment needs this field"), LenientCertificationAdjustmentNameLengthRule(max_length=86400), LenientCertificationAdjustmentContactEmailLengthRule(max_length=64), LenientCertificationAdjustmentChannelLengthRule(max_length=255), LenientCertificationAdjustmentCodePrefixRule(prefix="REF")],
    )


class LenientCertificationAdjustmentStore(Protocol):
    """Keeps lenient certification adjustments by code."""

    def find(self, code: str) -> LenientCertificationAdjustment | None: ...

    def save(self, item: LenientCertificationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCertificationAdjustment]: ...


@dataclass
class MemoryLenientCertificationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCertificationAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientCertificationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCertificationAdjustment) -> None:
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

    def list(self) -> list[LenientCertificationAdjustment]:
        out: list[LenientCertificationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_certification_adjustment_store() -> LenientCertificationAdjustmentStore:
    return MemoryLenientCertificationAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientCertificationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCertificationAdjustmentStore
    entries: dict[str, LenientCertificationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCertificationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCertificationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCertificationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCertificationAdjustment]:
        return self.inner.list()


def new_cached_lenient_certification_adjustment_store(
    inner: MemoryLenientCertificationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientCertificationAdjustmentStore:
    return CachedLenientCertificationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCertificationAdjustmentQuery:
    """Selects lenient certification adjustments. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCertificationAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCertificationAdjustment]) -> list[LenientCertificationAdjustment]:
        matched: list[LenientCertificationAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_certification_adjustments(
    store: LenientCertificationAdjustmentStore,
    query: LenientCertificationAdjustmentQuery,
) -> list[LenientCertificationAdjustment]:
    return query.apply(store.list())


class LenientCertificationAdjustmentModifier(Protocol):
    """One step of the lenient certification adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float: ...


@dataclass
class RoundingLenientCertificationAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientCertificationAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientCertificationAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientCertificationAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLenientCertificationAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientCertificationAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCertificationAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientCertificationAdjustmentEngine:
    """Runs the lenient certification adjustment steps in order and keeps a trace of each."""

    steps: list[LenientCertificationAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientCertificationAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientCertificationAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_certification_adjustment_engine(flags: Registry) -> LenientCertificationAdjustmentEngine:
    return LenientCertificationAdjustmentEngine(
        steps=[RoundingLenientCertificationAdjustmentAdjuster(step=0.25), TieredLenientCertificationAdjustmentAdjuster(bounds=[1507.0, 7704.0, 9333.0], rates=[0.88, 1.01, 1.02]), FlaggedLenientCertificationAdjustmentAdjuster(flags=flags, flag="lenient-certification-adjustment-primary", percent=-8.3), MinimumLenientCertificationAdjustmentAdjuster(minimum=20.1), PercentLenientCertificationAdjustmentAdjuster(percent=-14.2), CapLenientCertificationAdjustmentAdjuster(cap=8324.0)],
        trace=[],
        floor=4.7,
        ceiling=48667.1,
    )


@dataclass
class LenientCertificationAdjustmentDesk:
    """Moves lenient certification adjustments through their life cycle and keeps a journal of what it did."""

    store: LenientCertificationAdjustmentStore
    validator: LenientCertificationAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: LenientCertificationAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCertificationAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCertificationAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient certification adjustment {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_certification_adjustment_desk(
    store: LenientCertificationAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> LenientCertificationAdjustmentDesk:
    return LenientCertificationAdjustmentDesk(
        store=store,
        validator=default_lenient_certification_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_certification_adjustment_engine(flags),
    )


def lenient_certification_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_lenient_certification_adjustment(score: float) -> str:
    """Names the band a lenient certification adjustment score falls in."""
    if score < 38.2:
        return "watch"
    if score < 38.6:
        return "ok"
    if score < 93.6:
        return "high"
    return "medium"


def lenient_certification_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17803.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17803.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_glossary_term_exceptions_for_adjustment(
    items: list[TieredGlossaryTermException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_certification_adjustments_from_exception(
    items: list[TieredGlossaryTermException],
) -> list[LenientCertificationAdjustment]:
    out: list[LenientCertificationAdjustment] = []
    for item in items:
        derived = new_lenient_certification_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_lenient_certification_adjustment_extra(item: LenientCertificationAdjustment) -> str:
    return tiered_glossary_term_exception_bucket(item.measured_value())
