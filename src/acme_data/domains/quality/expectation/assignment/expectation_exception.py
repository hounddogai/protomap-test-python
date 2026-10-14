"""Expectation exceptions: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.schedule.incident_metric import IncidentMetric
from acme_data.domains.quality.incident.schedule.incident_schedule import normalize_incident_schedule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationExceptionStatus(StrEnum):
    """Where a expectation exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationException:
    """A expectation exception. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    ratio: float
    tags: list[str]
    reviewer: str
    status: ExpectationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationExceptionStatus) -> bool:
        match self.status:
            case ExpectationExceptionStatus.PROPOSED:
                return next_ == ExpectationExceptionStatus.APPROVED
            case ExpectationExceptionStatus.APPROVED:
                match next_:
                    case ExpectationExceptionStatus.REJECTED | ExpectationExceptionStatus.WITHDRAWN:
                        return True
                return False
            case ExpectationExceptionStatus.REJECTED:
                match next_:
                    case ExpectationExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> ExpectationException:
        return ExpectationException(
            code=self.code,
            name=self.name,
            unit=self.unit,
            ratio=self.ratio,
            tags=self.tags,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_expectation_exception(code: str, name: str) -> ExpectationException:
    """Starts a expectation exception in status proposed."""
    return ExpectationException(
        code=code,
        name=name,
        unit="",
        ratio=0.0,
        tags=[],
        reviewer="",
        status=ExpectationExceptionStatus.PROPOSED,
    )


class ExpectationExceptionRule(Protocol):
    """A rule a expectation exception must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationException) -> list[str]: ...


@dataclass
class ExpectationExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationExceptionRequiredNameRule:
    message: str

    def check(self, item: ExpectationException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationExceptionRequiredReviewerRule:
    message: str

    def check(self, item: ExpectationException) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationExceptionValidator:
    """Runs every rule of a expectation exception."""

    rules: list[ExpectationExceptionRule]

    def validate(self, item: ExpectationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_exception_validator() -> ExpectationExceptionValidator:
    return ExpectationExceptionValidator(
        rules=[ExpectationExceptionCodeLengthRule(max_length=64), ExpectationExceptionRequiredNameRule(message="expectation exception needs a value"), ExpectationExceptionRequiredReviewerRule(message="expectation exception needs a value")],
    )


class ExpectationExceptionStore(Protocol):
    """Keeps expectation exceptions by code."""

    def find(self, code: str) -> ExpectationException | None: ...

    def save(self, item: ExpectationException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationException]: ...


@dataclass
class MemoryExpectationExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationException]
    order: list[str]

    def find(self, code: str) -> ExpectationException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationException) -> None:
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

    def list(self) -> list[ExpectationException]:
        out: list[ExpectationException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_exception_store() -> ExpectationExceptionStore:
    return MemoryExpectationExceptionStore(items={}, order=[])


@dataclass
class CachedExpectationExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationExceptionStore
    entries: dict[str, ExpectationException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationException]:
        return self.inner.list()


def new_cached_expectation_exception_store(
    inner: MemoryExpectationExceptionStore,
    ttl: int,
    clock: Clock,
) -> ExpectationExceptionStore:
    return CachedExpectationExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationExceptionQuery:
    """Selects expectation exceptions. Empty fields match all."""

    unit: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationException) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationException]) -> list[ExpectationException]:
        matched: list[ExpectationException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_exceptions(
    store: ExpectationExceptionStore,
    query: ExpectationExceptionQuery,
) -> list[ExpectationException]:
    return query.apply(store.list())


class ExpectationExceptionStep(Protocol):
    """One step of the expectation exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationException, value: float) -> float: ...


@dataclass
class TieredExpectationExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExpectationExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationExceptionRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ExpectationException, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumExpectationExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedExpectationExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationExceptionEngine:
    """Runs the expectation exception steps in order and keeps a trace of each."""

    steps: list[ExpectationExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationException) -> float:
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

    def evaluate_all(self, items: list[ExpectationException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_exception_engine(flags: Registry) -> ExpectationExceptionEngine:
    return ExpectationExceptionEngine(
        steps=[TieredExpectationExceptionAdjuster(bounds=[5150.0, 5820.0], rates=[1.1, 0.91]), CapExpectationExceptionAdjuster(cap=23024.0), ExpectationExceptionRatioOffsetAdjuster(weight=0.92), MinimumExpectationExceptionAdjuster(minimum=47.8), FlaggedExpectationExceptionAdjuster(flags=flags, flag="expectation-exception-scheduled", percent=-0.4)],
        trace=[],
        floor=2.6,
        ceiling=1141.1,
    )


@dataclass
class ExpectationExceptionView:
    """How screens and exports show a expectation exception."""

    code: str
    name: str
    unit_text: str
    ratio: str
    reviewer: str
    status_label: str


def to_expectation_exception_view(item: ExpectationException) -> ExpectationExceptionView:
    return ExpectationExceptionView(
        code=item.code,
        name=item.name,
        unit_text=truncate(item.unit, 64),
        ratio=format(item.ratio, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_exception_views(items: list[ExpectationException]) -> list[ExpectationExceptionView]:
    views: list[ExpectationExceptionView] = []
    for item in items:
        views.append(to_expectation_exception_view(item))
    return views


def sum_expectation_exception_view(view: ExpectationExceptionView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class ExpectationExceptionWorkflow:
    """Moves expectation exceptions through their life cycle and keeps a journal of what it did."""

    store: ExpectationExceptionStore
    validator: ExpectationExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation exception {code} not found")
        result = self.engine.price(item)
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


def new_expectation_exception_workflow(
    store: ExpectationExceptionStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationExceptionWorkflow:
    return ExpectationExceptionWorkflow(
        store=store,
        validator=default_expectation_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_exception_engine(flags),
    )


def expectation_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def expectation_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def expectation_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_expectation_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_incident_metrics_for_exception(items: list[IncidentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_expectation_exceptions_from_metric(items: list[IncidentMetric]) -> list[ExpectationException]:
    out: list[ExpectationException] = []
    for item in items:
        derived = new_expectation_exception(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_expectation_exception(item: ExpectationException) -> str:
    return normalize_incident_schedule_code(item.code)
