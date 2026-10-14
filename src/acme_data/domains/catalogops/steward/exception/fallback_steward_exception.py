"""Fallback steward exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackStewardExceptionStatus(StrEnum):
    """Where a fallback steward exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackStewardException:
    """A fallback steward exception. Its code is unique within a tenant."""

    code: str
    label: str
    amount: float
    tags: list[str]
    discount: float
    null_ratio: float
    threshold: float
    summary: str
    status: FallbackStewardExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardExceptionStatus) -> bool:
        match self.status:
            case FallbackStewardExceptionStatus.CREATED:
                match next_:
                    case FallbackStewardExceptionStatus.VALIDATED:
                        return True
                return False
            case FallbackStewardExceptionStatus.VALIDATED:
                match next_:
                    case FallbackStewardExceptionStatus.RETIRED:
                        return True
                return False
            case FallbackStewardExceptionStatus.PUBLISHED:
                return next_ == FallbackStewardExceptionStatus.RETIRED
        return False

    def move_to(self, next_: FallbackStewardExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback steward exception'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(self.threshold * self.discount, 2)

    def copy(self) -> FallbackStewardException:
        return FallbackStewardException(
            code=self.code,
            label=self.label,
            amount=self.amount,
            tags=self.tags,
            discount=self.discount,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_steward_exception(code: str, label: str) -> FallbackStewardException:
    """Starts a fallback steward exception in status created."""
    return FallbackStewardException(
        code=code,
        label=label,
        amount=0.0,
        tags=[],
        discount=0.0,
        null_ratio=0.0,
        threshold=0.0,
        summary="",
        status=FallbackStewardExceptionStatus.CREATED,
    )


class FallbackStewardExceptionRule(Protocol):
    """A rule a fallback steward exception must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardException) -> list[str]: ...


@dataclass
class FallbackStewardExceptionRequiredSummaryRule:
    message: str

    def check(self, item: FallbackStewardException) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: FallbackStewardException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardExceptionRequiredCodeRule:
    message: str

    def check(self, item: FallbackStewardException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardExceptionAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: FallbackStewardException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is missing"]
        return []


@dataclass
class FallbackStewardExceptionTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackStewardException) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackStewardExceptionAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStewardException) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackStewardExceptionValidator:
    """Runs every rule of a fallback steward exception."""

    rules: list[FallbackStewardExceptionRule]

    def validate(self, item: FallbackStewardException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackStewardException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_exception_validator() -> FallbackStewardExceptionValidator:
    return FallbackStewardExceptionValidator(
        rules=[FallbackStewardExceptionRequiredSummaryRule(message="fallback steward exception needs this field"), FallbackStewardExceptionSummaryLengthRule(max_length=1000), FallbackStewardExceptionRequiredCodeRule(message="fallback steward exception needs this field"), FallbackStewardExceptionAllowedSummaryRule(allowed=["lenient", "batched", "strict"]), FallbackStewardExceptionTagsLimitRule(max_count=3600, banned=["global", "fallback", "lenient"]), FallbackStewardExceptionAmountRangeRule(min=5.9, max=4981.5)],
    )


class FallbackStewardExceptionStore(Protocol):
    """Keeps fallback steward exceptions by code."""

    def find(self, code: str) -> FallbackStewardException | None: ...

    def save(self, item: FallbackStewardException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardException]: ...


@dataclass
class MemoryFallbackStewardExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardException]
    order: list[str]

    def find(self, code: str) -> FallbackStewardException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardException) -> None:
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

    def list(self) -> list[FallbackStewardException]:
        out: list[FallbackStewardException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_exception_store() -> FallbackStewardExceptionStore:
    return MemoryFallbackStewardExceptionStore(items={}, order=[])


@dataclass
class CachedFallbackStewardExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardExceptionStore
    entries: dict[str, FallbackStewardException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardException]:
        return self.inner.list()


def new_cached_fallback_steward_exception_store(
    inner: MemoryFallbackStewardExceptionStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardExceptionStore:
    return CachedFallbackStewardExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardExceptionQuery:
    """Selects fallback steward exceptions. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardException]) -> list[FallbackStewardException]:
        matched: list[FallbackStewardException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_exceptions(
    store: FallbackStewardExceptionStore,
    query: FallbackStewardExceptionQuery,
) -> list[FallbackStewardException]:
    return query.apply(store.list())


class FallbackStewardExceptionModifier(Protocol):
    """One step of the fallback steward exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStewardException, value: float) -> float: ...


@dataclass
class MinimumFallbackStewardExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStewardException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackStewardExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStewardException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackStewardExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStewardException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackStewardExceptionEngine:
    """Runs the fallback steward exception steps in order and keeps a trace of each."""

    steps: list[FallbackStewardExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStewardException) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[FallbackStewardException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_steward_exception_engine() -> FallbackStewardExceptionEngine:
    return FallbackStewardExceptionEngine(
        steps=[MinimumFallbackStewardExceptionAdjuster(minimum=4.8), TieredFallbackStewardExceptionAdjuster(bounds=[1290.0, 1697.0, 1949.0, 8596.0], rates=[1.01, 1.01, 0.87, 1.18]), RoundingFallbackStewardExceptionAdjuster(step=5.0)],
        trace=[],
        floor=2.0,
        ceiling=40492.5,
    )


@dataclass
class FallbackStewardExceptionView:
    """How screens and exports show a fallback steward exception."""

    code: str
    label: str
    amount: str
    discount_text: str
    null_ratio: str
    threshold: str
    summary_text: str
    status_label: str


def to_fallback_steward_exception_view(item: FallbackStewardException) -> FallbackStewardExceptionView:
    return FallbackStewardExceptionView(
        code=item.code,
        label=item.label,
        amount=format(item.amount, ".2f"),
        discount_text=format(item.discount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_exception_views(
    items: list[FallbackStewardException],
) -> list[FallbackStewardExceptionView]:
    views: list[FallbackStewardExceptionView] = []
    for item in items:
        views.append(to_fallback_steward_exception_view(item))
    return views


def sum_fallback_steward_exception_view(view: FallbackStewardExceptionView) -> float:
    parsed_amount = float(view.amount)
    parsed_discount = float(view.discount_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_amount + parsed_discount + parsed_null_ratio


@dataclass
class FallbackStewardExceptionDesk:
    """Moves fallback steward exceptions through their life cycle and keeps a journal of what it did."""

    store: FallbackStewardExceptionStore
    validator: FallbackStewardExceptionValidator
    clock: Clock
    journal: list[str]
    engine: FallbackStewardExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback steward exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackStewardExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback steward exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackStewardExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback steward exception {code} not found")
        result = self.engine.price(item)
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


def new_fallback_steward_exception_desk(
    store: FallbackStewardExceptionStore,
    clock: Clock,
) -> FallbackStewardExceptionDesk:
    return FallbackStewardExceptionDesk(
        store=store,
        validator=default_fallback_steward_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_steward_exception_engine(),
    )


def normalize_fallback_steward_exception_code(code: str) -> str:
    """Puts a fallback steward exception code in its canonical FSE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSE-"):
        return clean
    return f"FSE-{clean.replace(' ', '-')}"


def fallback_steward_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
