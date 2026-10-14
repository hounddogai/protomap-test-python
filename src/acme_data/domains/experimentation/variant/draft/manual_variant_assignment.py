"""Manual variant assignments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualVariantAssignmentStatus(StrEnum):
    """Where a manual variant assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualVariantAssignment:
    """A manual variant assignment as the variant team keeps it."""

    code: str
    name: str
    job_id: str
    watermark: int
    external_ref: str
    locale: str
    archived: bool
    channel: str
    model_id: str
    weight: float
    status: ManualVariantAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualVariantAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualVariantAssignmentStatus) -> bool:
        match self.status:
            case ManualVariantAssignmentStatus.IDLE:
                return next_ == ManualVariantAssignmentStatus.WARMING or next_ == ManualVariantAssignmentStatus.READY
            case ManualVariantAssignmentStatus.WARMING:
                match next_:
                    case ManualVariantAssignmentStatus.DRAINING | ManualVariantAssignmentStatus.STOPPED:
                        return True
                return False
            case ManualVariantAssignmentStatus.READY:
                return next_ == ManualVariantAssignmentStatus.DRAINING or next_ == ManualVariantAssignmentStatus.STOPPED
            case ManualVariantAssignmentStatus.DRAINING:
                match next_:
                    case ManualVariantAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualVariantAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual variant assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.watermark) + self.weight, 2)

    def copy(self) -> ManualVariantAssignment:
        return ManualVariantAssignment(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            watermark=self.watermark,
            external_ref=self.external_ref,
            locale=self.locale,
            archived=self.archived,
            channel=self.channel,
            model_id=self.model_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_variant_assignment(code: str, name: str) -> ManualVariantAssignment:
    """Starts a manual variant assignment in status idle."""
    return ManualVariantAssignment(
        code=code,
        name=name,
        job_id="",
        watermark=0,
        external_ref="",
        locale="",
        archived=False,
        channel="",
        model_id="",
        weight=0.0,
        status=ManualVariantAssignmentStatus.IDLE,
    )


class ManualVariantAssignmentRule(Protocol):
    """A rule a manual variant assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualVariantAssignment) -> list[str]: ...


@dataclass
class ManualVariantAssignmentNameLengthRule:
    max_length: int

    def check(self, item: ManualVariantAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualVariantAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantAssignmentArchivedGuardRule:
    limit: int

    def check(self, item: ManualVariantAssignment) -> list[str]:
        if item.archived and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while archived"]
        return []


@dataclass
class ManualVariantAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: ManualVariantAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class ManualVariantAssignmentValidator:
    """Runs every rule of a manual variant assignment."""

    rules: list[ManualVariantAssignmentRule]

    def validate(self, item: ManualVariantAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualVariantAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualVariantAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_variant_assignment_validator() -> ManualVariantAssignmentValidator:
    return ManualVariantAssignmentValidator(
        rules=[ManualVariantAssignmentNameLengthRule(max_length=86400), ManualVariantAssignmentCodeLengthRule(max_length=16), ManualVariantAssignmentArchivedGuardRule(limit=16), ManualVariantAssignmentAllowedNameRule(allowed=["capped", "weighted"])],
    )


class ManualVariantAssignmentStore(Protocol):
    """Keeps manual variant assignments by code."""

    def find(self, code: str) -> ManualVariantAssignment | None: ...

    def save(self, item: ManualVariantAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualVariantAssignment]: ...


@dataclass
class MemoryManualVariantAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualVariantAssignment]
    order: list[str]

    def find(self, code: str) -> ManualVariantAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualVariantAssignment) -> None:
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

    def list(self) -> list[ManualVariantAssignment]:
        out: list[ManualVariantAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_variant_assignment_store() -> ManualVariantAssignmentStore:
    return MemoryManualVariantAssignmentStore(items={}, order=[])


@dataclass
class CachedManualVariantAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualVariantAssignmentStore
    entries: dict[str, ManualVariantAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualVariantAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualVariantAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualVariantAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualVariantAssignment]:
        return self.inner.list()


def new_cached_manual_variant_assignment_store(
    inner: MemoryManualVariantAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualVariantAssignmentStore:
    return CachedManualVariantAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualVariantAssignmentQuery:
    """Selects manual variant assignments. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualVariantAssignment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualVariantAssignment]) -> list[ManualVariantAssignment]:
        matched: list[ManualVariantAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_variant_assignments(
    store: ManualVariantAssignmentStore,
    query: ManualVariantAssignmentQuery,
) -> list[ManualVariantAssignment]:
    return query.apply(store.list())


class ManualVariantAssignmentAdjuster(Protocol):
    """One step of the manual variant assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualVariantAssignment, value: float) -> float: ...


@dataclass
class TieredManualVariantAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualVariantAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualVariantAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleManualVariantAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualVariantAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualVariantAssignmentWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ManualVariantAssignment, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ManualVariantAssignmentEngine:
    """Runs the manual variant assignment steps in order and keeps a trace of each."""

    steps: list[ManualVariantAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualVariantAssignment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualVariantAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_variant_assignment_engine(flags: Registry) -> ManualVariantAssignmentEngine:
    return ManualVariantAssignmentEngine(
        steps=[TieredManualVariantAssignmentAdjuster(bounds=[486.0, 5905.0, 6255.0], rates=[0.86, 0.85, 1.14]), PercentManualVariantAssignmentAdjuster(percent=-15.2), MinimumManualVariantAssignmentAdjuster(minimum=6.1), LocaleManualVariantAssignmentAdjuster(factors={"west": 1.07}), FlaggedManualVariantAssignmentAdjuster(flags=flags, flag="manual-variant-assignment-scheduled", percent=-6.7), ManualVariantAssignmentWeightOffsetAdjuster(weight=0.98)],
        trace=[],
        floor=1.1,
        ceiling=94231.8,
    )


@dataclass
class ManualVariantAssignmentCoordinator:
    """Moves manual variant assignments through their life cycle and keeps a journal of what it did."""

    store: ManualVariantAssignmentStore
    validator: ManualVariantAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualVariantAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual variant assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualVariantAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual variant assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualVariantAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual variant assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_manual_variant_assignment_coordinator(
    store: ManualVariantAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> ManualVariantAssignmentCoordinator:
    return ManualVariantAssignmentCoordinator(
        store=store,
        validator=default_manual_variant_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_variant_assignment_engine(flags),
    )


def merge_manual_variant_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_variant_assignment_code(code: str) -> str:
    """Puts a manual variant assignment code in its canonical MVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MVA-"):
        return clean
    return f"MVA-{clean.replace(' ', '-')}"


def manual_variant_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def manual_variant_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
