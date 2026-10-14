"""Manual parameter exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualParameterExceptionStatus(StrEnum):
    """Where a manual parameter exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualParameterException:
    """A manual parameter exception as the parameter team keeps it."""

    code: str
    title: str
    created_at: int
    unit: str
    weight: float
    expires_at: int
    sample_rate: float
    owner_id: str
    contact_email: str
    attributes: dict[str, str]
    minimum: float
    status: ManualParameterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterExceptionStatus) -> bool:
        match self.status:
            case ManualParameterExceptionStatus.IDLE:
                match next_:
                    case ManualParameterExceptionStatus.READY:
                        return True
                return False
            case ManualParameterExceptionStatus.WARMING:
                return next_ == ManualParameterExceptionStatus.READY or next_ == ManualParameterExceptionStatus.DRAINING
            case ManualParameterExceptionStatus.READY:
                match next_:
                    case ManualParameterExceptionStatus.DRAINING | ManualParameterExceptionStatus.STOPPED:
                        return True
                return False
            case ManualParameterExceptionStatus.DRAINING:
                return next_ == ManualParameterExceptionStatus.STOPPED
        return False

    def move_to(self, next_: ManualParameterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.expires_at) * self.weight, 2)

    def copy(self) -> ManualParameterException:
        return ManualParameterException(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            unit=self.unit,
            weight=self.weight,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            attributes=self.attributes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_parameter_exception(code: str, title: str) -> ManualParameterException:
    """Starts a manual parameter exception in status idle."""
    return ManualParameterException(
        code=code,
        title=title,
        created_at=0,
        unit="",
        weight=0.0,
        expires_at=0,
        sample_rate=0.0,
        owner_id="",
        contact_email="",
        attributes={},
        minimum=0.0,
        status=ManualParameterExceptionStatus.IDLE,
    )


class ManualParameterExceptionRule(Protocol):
    """A rule a manual parameter exception must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterException) -> list[str]: ...


@dataclass
class ManualParameterExceptionRequiredTitleRule:
    message: str

    def check(self, item: ManualParameterException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterExceptionUnitLengthRule:
    max_length: int

    def check(self, item: ManualParameterException) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterExceptionTitleLengthRule:
    max_length: int

    def check(self, item: ManualParameterException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterExceptionCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualParameterException) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ManualParameterExceptionRequiredCodeRule:
    message: str

    def check(self, item: ManualParameterException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterExceptionValidator:
    """Runs every rule of a manual parameter exception."""

    rules: list[ManualParameterExceptionRule]

    def validate(self, item: ManualParameterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualParameterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_exception_validator() -> ManualParameterExceptionValidator:
    return ManualParameterExceptionValidator(
        rules=[ManualParameterExceptionRequiredTitleRule(message="manual parameter exception needs this field"), ManualParameterExceptionUnitLengthRule(max_length=1000), ManualParameterExceptionTitleLengthRule(max_length=16), ManualParameterExceptionCreatedAtRangeRule(min=32, max=1000), ManualParameterExceptionRequiredCodeRule(message="manual parameter exception needs an entry")],
    )


class ManualParameterExceptionStore(Protocol):
    """Keeps manual parameter exceptions by code."""

    def find(self, code: str) -> ManualParameterException | None: ...

    def save(self, item: ManualParameterException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterException]: ...


@dataclass
class MemoryManualParameterExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterException]
    order: list[str]

    def find(self, code: str) -> ManualParameterException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterException) -> None:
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

    def list(self) -> list[ManualParameterException]:
        out: list[ManualParameterException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_exception_store() -> ManualParameterExceptionStore:
    return MemoryManualParameterExceptionStore(items={}, order=[])


@dataclass
class CachedManualParameterExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterExceptionStore
    entries: dict[str, ManualParameterException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterException]:
        return self.inner.list()


def new_cached_manual_parameter_exception_store(
    inner: MemoryManualParameterExceptionStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterExceptionStore:
    return CachedManualParameterExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterExceptionQuery:
    """Selects manual parameter exceptions. Empty fields match all."""

    unit: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterException) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterException]) -> list[ManualParameterException]:
        matched: list[ManualParameterException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_exceptions(
    store: ManualParameterExceptionStore,
    query: ManualParameterExceptionQuery,
) -> list[ManualParameterException]:
    return query.apply(store.list())


class ManualParameterExceptionFactor(Protocol):
    """One step of the manual parameter exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterException, value: float) -> float: ...


@dataclass
class RoundingManualParameterExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualParameterExceptionCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapManualParameterExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualParameterExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitManualParameterExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualParameterExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualParameterException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualParameterExceptionEngine:
    """Runs the manual parameter exception steps in order and keeps a trace of each."""

    steps: list[ManualParameterExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualParameterException) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualParameterException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_parameter_exception_engine() -> ManualParameterExceptionEngine:
    return ManualParameterExceptionEngine(
        steps=[RoundingManualParameterExceptionAdjuster(step=1.0), ManualParameterExceptionCreatedAtOffsetAdjuster(weight=0.57), CapManualParameterExceptionAdjuster(cap=15437.0), PercentManualParameterExceptionAdjuster(percent=8.6), UnitManualParameterExceptionAdjuster(factors={"central": 0.83, "east": 1.12, "south": 0.72}), MinimumManualParameterExceptionAdjuster(minimum=28.1)],
        trace=[],
        floor=3.5,
        ceiling=46863.7,
    )


@dataclass
class ManualParameterExceptionView:
    """How screens and exports show a manual parameter exception."""

    code: str
    title_text: str
    created_at_text: str
    unit: str
    weight: str
    expires_at_text: str
    sample_rate_text: str
    owner_id: str
    contact_email_text: str
    minimum: str
    status_label: str


def to_manual_parameter_exception_view(item: ManualParameterException) -> ManualParameterExceptionView:
    return ManualParameterExceptionView(
        code=item.code,
        title_text=item.title,
        created_at_text=str(item.created_at),
        unit=truncate(item.unit, 120),
        weight=format(item.weight, ".2f"),
        expires_at_text=str(item.expires_at),
        sample_rate_text=format(item.sample_rate, ".2f"),
        owner_id=item.owner_id,
        contact_email_text=truncate(item.contact_email, 64),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_parameter_exception_views(
    items: list[ManualParameterException],
) -> list[ManualParameterExceptionView]:
    views: list[ManualParameterExceptionView] = []
    for item in items:
        views.append(to_manual_parameter_exception_view(item))
    return views


def sum_manual_parameter_exception_view(view: ManualParameterExceptionView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_weight = float(view.weight)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_created_at) + parsed_weight + float(parsed_expires_at)


@dataclass
class ManualParameterExceptionWorkflow:
    """Moves manual parameter exceptions through their life cycle and keeps a journal of what it did."""

    store: ManualParameterExceptionStore
    validator: ManualParameterExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ManualParameterExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter exception {code} not found")
        result = self.engine.evaluate(item)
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


def new_manual_parameter_exception_workflow(
    store: ManualParameterExceptionStore,
    clock: Clock,
) -> ManualParameterExceptionWorkflow:
    return ManualParameterExceptionWorkflow(
        store=store,
        validator=default_manual_parameter_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_parameter_exception_engine(),
    )


def merge_manual_parameter_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_parameter_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
