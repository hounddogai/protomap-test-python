"""Expectation digests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_template.manual_check_run_template import (
    ManualCheckRunTemplate,
    manual_check_run_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationDigestStatus(StrEnum):
    """Where a expectation digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExpectationDigest:
    """One expectation digest, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    floor_value: float
    quantity: int
    name: str
    unit: str
    maximum: float
    job_id: str
    minimum: float
    status: ExpectationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExpectationDigestStatus) -> bool:
        match self.status:
            case ExpectationDigestStatus.NEW:
                return next_ == ExpectationDigestStatus.RUNNING or next_ == ExpectationDigestStatus.FAILED
            case ExpectationDigestStatus.QUEUED:
                match next_:
                    case ExpectationDigestStatus.FAILED:
                        return True
                return False
            case ExpectationDigestStatus.RUNNING:
                match next_:
                    case ExpectationDigestStatus.FAILED:
                        return True
                return False
            case ExpectationDigestStatus.DONE:
                return next_ == ExpectationDigestStatus.FAILED
        return False

    def move_to(self, next_: ExpectationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'expectation digest'} {self.code}"

    def net_total(self) -> float:
        return round(self.maximum * float(self.quantity), 2)

    def copy(self) -> ExpectationDigest:
        return ExpectationDigest(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            quantity=self.quantity,
            name=self.name,
            unit=self.unit,
            maximum=self.maximum,
            job_id=self.job_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_expectation_digest(code: str, label: str) -> ExpectationDigest:
    """Starts a expectation digest in status new."""
    return ExpectationDigest(
        code=code,
        label=label,
        duration_minutes=0,
        floor_value=0.0,
        quantity=0,
        name="",
        unit="",
        maximum=0.0,
        job_id="",
        minimum=0.0,
        status=ExpectationDigestStatus.NEW,
    )


class ExpectationDigestRule(Protocol):
    """A rule a expectation digest must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationDigest) -> list[str]: ...


@dataclass
class ExpectationDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExpectationDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class ExpectationDigestNameLengthRule:
    max_length: int

    def check(self, item: ExpectationDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationDigestUnitLengthRule:
    max_length: int

    def check(self, item: ExpectationDigest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationDigestRequiredNameRule:
    message: str

    def check(self, item: ExpectationDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationDigestRequiredUnitRule:
    message: str

    def check(self, item: ExpectationDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationDigestValidator:
    """Runs every rule of a expectation digest."""

    rules: list[ExpectationDigestRule]

    def validate(self, item: ExpectationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_digest_validator() -> ExpectationDigestValidator:
    return ExpectationDigestValidator(
        rules=[ExpectationDigestAllowedNameRule(allowed=["strict", "adaptive", "primary"]), ExpectationDigestNameLengthRule(max_length=64), ExpectationDigestUnitLengthRule(max_length=1000), ExpectationDigestRequiredNameRule(message="expectation digest needs a value"), ExpectationDigestRequiredUnitRule(message="expectation digest needs an entry")],
    )


class ExpectationDigestStore(Protocol):
    """Keeps expectation digests by code."""

    def find(self, code: str) -> ExpectationDigest | None: ...

    def save(self, item: ExpectationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationDigest]: ...


@dataclass
class MemoryExpectationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationDigest]
    order: list[str]

    def find(self, code: str) -> ExpectationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationDigest) -> None:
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

    def list(self) -> list[ExpectationDigest]:
        out: list[ExpectationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_digest_store() -> ExpectationDigestStore:
    return MemoryExpectationDigestStore(items={}, order=[])


@dataclass
class CachedExpectationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationDigestStore
    entries: dict[str, ExpectationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationDigest]:
        return self.inner.list()


def new_cached_expectation_digest_store(
    inner: MemoryExpectationDigestStore,
    ttl: int,
    clock: Clock,
) -> ExpectationDigestStore:
    return CachedExpectationDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationDigestQuery:
    """Selects expectation digests. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationDigest]) -> list[ExpectationDigest]:
        matched: list[ExpectationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_digests(
    store: ExpectationDigestStore,
    query: ExpectationDigestQuery,
) -> list[ExpectationDigest]:
    return query.apply(store.list())


class ExpectationDigestAdjuster(Protocol):
    """One step of the expectation digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationDigest, value: float) -> float: ...


@dataclass
class MinimumExpectationDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExpectationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedExpectationDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitExpectationDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ExpectationDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationDigestQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ExpectationDigest, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class ExpectationDigestEngine:
    """Runs the expectation digest steps in order and keeps a trace of each."""

    steps: list[ExpectationDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExpectationDigest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_expectation_digest_engine(flags: Registry) -> ExpectationDigestEngine:
    return ExpectationDigestEngine(
        steps=[MinimumExpectationDigestAdjuster(minimum=37.5), CapExpectationDigestAdjuster(cap=25466.0), FlaggedExpectationDigestAdjuster(flags=flags, flag="expectation-digest-batched", percent=1.5), UnitExpectationDigestAdjuster(factors={"online": 1.26, "south": 0.91, "east": 0.8}), ExpectationDigestQuantityOffsetAdjuster(weight=0.06)],
        trace=[],
        floor=3.3,
        ceiling=73180.7,
    )


@dataclass
class ExpectationDigestView:
    """How screens and exports show a expectation digest."""

    code_text: str
    label: str
    duration_minutes: str
    floor_value_text: str
    quantity: str
    name: str
    unit: str
    maximum: str
    job_id: str
    minimum_text: str
    status_label: str


def to_expectation_digest_view(item: ExpectationDigest) -> ExpectationDigestView:
    return ExpectationDigestView(
        code_text=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        floor_value_text=format(item.floor_value, ".2f"),
        quantity=str(item.quantity),
        name=item.name,
        unit=item.unit,
        maximum=format(item.maximum, ".2f"),
        job_id=truncate(item.job_id, 120),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_digest_views(items: list[ExpectationDigest]) -> list[ExpectationDigestView]:
    views: list[ExpectationDigestView] = []
    for item in items:
        views.append(to_expectation_digest_view(item))
    return views


def sum_expectation_digest_view(view: ExpectationDigestView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_floor_value = float(view.floor_value_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_duration_minutes) + parsed_floor_value + float(parsed_quantity)


@dataclass
class ExpectationDigestManager:
    """Moves expectation digests through their life cycle and keeps a journal of what it did."""

    store: ExpectationDigestStore
    validator: ExpectationDigestValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_expectation_digest_manager(
    store: ExpectationDigestStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationDigestManager:
    return ExpectationDigestManager(
        store=store,
        validator=default_expectation_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_digest_engine(flags),
    )


def probe_expectation_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_expectation_digest(score: float) -> str:
    """Names the band a expectation digest score falls in."""
    if score < 24.4:
        return "ok"
    if score < 87.9:
        return "elevated"
    return "minimal"


def expectation_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_manual_check_run_templates_for_digest(items: list[ManualCheckRunTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_expectation_digests_from_template(items: list[ManualCheckRunTemplate]) -> list[ExpectationDigest]:
    out: list[ExpectationDigest] = []
    for item in items:
        derived = new_expectation_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_expectation_digest(item: ExpectationDigest) -> str:
    return manual_check_run_template_bucket(item.net_total())
