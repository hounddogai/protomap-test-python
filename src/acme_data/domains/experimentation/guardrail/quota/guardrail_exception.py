"""Guardrail exceptions: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.score.exposure_budget import exposure_budget_weight
from acme_data.domains.experimentation.exposure.score.exposure_cycle import ExposureCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GuardrailExceptionStatus(StrEnum):
    """Where a guardrail exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailException:
    """One guardrail exception, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    partition: str
    description: str
    visible: bool
    summary: str
    drift: float
    status: GuardrailExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailExceptionStatus) -> bool:
        match self.status:
            case GuardrailExceptionStatus.PLANNED:
                match next_:
                    case GuardrailExceptionStatus.CANCELLED:
                        return True
                return False
            case GuardrailExceptionStatus.SCHEDULED:
                return next_ == GuardrailExceptionStatus.COMPLETED
            case GuardrailExceptionStatus.IN_PROGRESS:
                match next_:
                    case GuardrailExceptionStatus.COMPLETED:
                        return True
                return False
            case GuardrailExceptionStatus.COMPLETED:
                match next_:
                    case GuardrailExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> GuardrailException:
        return GuardrailException(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            partition=self.partition,
            description=self.description,
            visible=self.visible,
            summary=self.summary,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_exception(code: str, name: str) -> GuardrailException:
    """Starts a guardrail exception in status planned."""
    return GuardrailException(
        code=code,
        name=name,
        checksum="",
        partition="",
        description="",
        visible=False,
        summary="",
        drift=0.0,
        status=GuardrailExceptionStatus.PLANNED,
    )


class GuardrailExceptionRule(Protocol):
    """A rule a guardrail exception must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailException) -> list[str]: ...


@dataclass
class GuardrailExceptionRequiredCodeRule:
    message: str

    def check(self, item: GuardrailException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailExceptionAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: GuardrailException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is inconsistent"]
        return []


@dataclass
class GuardrailExceptionCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailExceptionValidator:
    """Runs every rule of a guardrail exception."""

    rules: list[GuardrailExceptionRule]

    def validate(self, item: GuardrailException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_exception_validator() -> GuardrailExceptionValidator:
    return GuardrailExceptionValidator(
        rules=[GuardrailExceptionRequiredCodeRule(message="guardrail exception needs this field"), GuardrailExceptionAllowedChecksumRule(allowed=["default", "legacy"]), GuardrailExceptionCodePrefixRule(prefix="Q")],
    )


class GuardrailExceptionStore(Protocol):
    """Keeps guardrail exceptions by code."""

    def find(self, code: str) -> GuardrailException | None: ...

    def save(self, item: GuardrailException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailException]: ...


@dataclass
class MemoryGuardrailExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailException]
    order: list[str]

    def find(self, code: str) -> GuardrailException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailException) -> None:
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

    def list(self) -> list[GuardrailException]:
        out: list[GuardrailException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_exception_store() -> GuardrailExceptionStore:
    return MemoryGuardrailExceptionStore(items={}, order=[])


@dataclass
class CachedGuardrailExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailExceptionStore
    entries: dict[str, GuardrailException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailException]:
        return self.inner.list()


def new_cached_guardrail_exception_store(
    inner: MemoryGuardrailExceptionStore,
    ttl: int,
    clock: Clock,
) -> GuardrailExceptionStore:
    return CachedGuardrailExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailExceptionQuery:
    """Selects guardrail exceptions. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailException]) -> list[GuardrailException]:
        matched: list[GuardrailException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_exceptions(
    store: GuardrailExceptionStore,
    query: GuardrailExceptionQuery,
) -> list[GuardrailException]:
    return query.apply(store.list())


class GuardrailExceptionStep(Protocol):
    """One step of the guardrail exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailException, value: float) -> float: ...


@dataclass
class PercentGuardrailExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameGuardrailExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GuardrailException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GuardrailExceptionDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: GuardrailException, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredGuardrailExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGuardrailExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGuardrailExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailExceptionEngine:
    """Runs the guardrail exception steps in order and keeps a trace of each."""

    steps: list[GuardrailExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailException) -> float:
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

    def evaluate_all(self, items: list[GuardrailException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_exception_engine(flags: Registry) -> GuardrailExceptionEngine:
    return GuardrailExceptionEngine(
        steps=[PercentGuardrailExceptionAdjuster(percent=-19.3), NameGuardrailExceptionAdjuster(factors={"online": 0.84}), GuardrailExceptionDriftOffsetAdjuster(weight=0.28), TieredGuardrailExceptionAdjuster(bounds=[4108.0, 5754.0], rates=[1.16, 1.09]), MinimumGuardrailExceptionAdjuster(minimum=11.3), FlaggedGuardrailExceptionAdjuster(flags=flags, flag="guardrail-exception-scheduled", percent=6.8)],
        trace=[],
        floor=1.6,
        ceiling=98843.2,
    )


@dataclass
class GuardrailExceptionView:
    """How screens and exports show a guardrail exception."""

    code: str
    name: str
    checksum: str
    partition: str
    description: str
    visible: str
    summary_text: str
    drift_text: str
    status_label: str


def to_guardrail_exception_view(item: GuardrailException) -> GuardrailExceptionView:
    return GuardrailExceptionView(
        code=item.code,
        name=item.name,
        checksum=item.checksum,
        partition=item.partition,
        description=item.description,
        visible=f"{item.visible}",
        summary_text=item.summary,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_exception_views(items: list[GuardrailException]) -> list[GuardrailExceptionView]:
    views: list[GuardrailExceptionView] = []
    for item in items:
        views.append(to_guardrail_exception_view(item))
    return views


def sum_guardrail_exception_view(view: GuardrailExceptionView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


@dataclass
class GuardrailExceptionManager:
    """Moves guardrail exceptions through their life cycle and keeps a journal of what it did."""

    store: GuardrailExceptionStore
    validator: GuardrailExceptionValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail exception {code} not found")
        result = self.engine.evaluate(item)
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


def new_guardrail_exception_manager(
    store: GuardrailExceptionStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailExceptionManager:
    return GuardrailExceptionManager(
        store=store,
        validator=default_guardrail_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_exception_engine(flags),
    )


def guardrail_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_guardrail_exception(score: float) -> str:
    """Names the band a guardrail exception score falls in."""
    if score < 28.4:
        return "elevated"
    if score < 61.9:
        return "ok"
    if score < 84.1:
        return "watch"
    if score < 99.1:
        return "low"
    return "minimal"


def merge_guardrail_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_exposure_cycles_for_exception(items: list[ExposureCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_guardrail_exceptions_from_cycle(items: list[ExposureCycle]) -> list[GuardrailException]:
    out: list[GuardrailException] = []
    for item in items:
        derived = new_guardrail_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_guardrail_exception(item: GuardrailException) -> float:
    return exposure_budget_weight(2, True)
