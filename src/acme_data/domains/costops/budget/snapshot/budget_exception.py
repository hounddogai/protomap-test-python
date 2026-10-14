"""Budget exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BudgetExceptionStatus(StrEnum):
    """Where a budget exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetException:
    """The record of a budget exception and its current status."""

    code: str
    name: str
    drift: float
    discount: float
    country: str
    external_ref: str
    bytes_scanned: int
    status: BudgetExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetExceptionStatus) -> bool:
        match self.status:
            case BudgetExceptionStatus.PROPOSED:
                return next_ == BudgetExceptionStatus.REJECTED or next_ == BudgetExceptionStatus.WITHDRAWN
            case BudgetExceptionStatus.APPROVED:
                match next_:
                    case BudgetExceptionStatus.WITHDRAWN:
                        return True
                return False
            case BudgetExceptionStatus.REJECTED:
                match next_:
                    case BudgetExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'budget exception'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) * self.drift, 2)

    def copy(self) -> BudgetException:
        return BudgetException(
            code=self.code,
            name=self.name,
            drift=self.drift,
            discount=self.discount,
            country=self.country,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_budget_exception(code: str, name: str) -> BudgetException:
    """Starts a budget exception in status proposed."""
    return BudgetException(
        code=code,
        name=name,
        drift=0.0,
        discount=0.0,
        country="",
        external_ref="",
        bytes_scanned=0,
        status=BudgetExceptionStatus.PROPOSED,
    )


class BudgetExceptionRule(Protocol):
    """A rule a budget exception must pass. Check returns its problems, or none."""

    def check(self, item: BudgetException) -> list[str]: ...


@dataclass
class BudgetExceptionRequiredExternalRefRule:
    message: str

    def check(self, item: BudgetException) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetExceptionRequiredCodeRule:
    message: str

    def check(self, item: BudgetException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetExceptionRequiredCountryRule:
    message: str

    def check(self, item: BudgetException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetExceptionCodeLengthRule:
    max_length: int

    def check(self, item: BudgetException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetExceptionCountryLengthRule:
    max_length: int

    def check(self, item: BudgetException) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetExceptionExternalRefLengthRule:
    max_length: int

    def check(self, item: BudgetException) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetExceptionValidator:
    """Runs every rule of a budget exception."""

    rules: list[BudgetExceptionRule]

    def validate(self, item: BudgetException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_exception_validator() -> BudgetExceptionValidator:
    return BudgetExceptionValidator(
        rules=[BudgetExceptionRequiredExternalRefRule(message="budget exception needs an entry"), BudgetExceptionRequiredCodeRule(message="budget exception needs a value"), BudgetExceptionRequiredCountryRule(message="budget exception needs an entry"), BudgetExceptionCodeLengthRule(max_length=64), BudgetExceptionCountryLengthRule(max_length=3600), BudgetExceptionExternalRefLengthRule(max_length=32)],
    )


class BudgetExceptionStore(Protocol):
    """Keeps budget exceptions by code."""

    def find(self, code: str) -> BudgetException | None: ...

    def save(self, item: BudgetException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetException]: ...


@dataclass
class MemoryBudgetExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetException]
    order: list[str]

    def find(self, code: str) -> BudgetException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetException) -> None:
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

    def list(self) -> list[BudgetException]:
        out: list[BudgetException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_exception_store() -> BudgetExceptionStore:
    return MemoryBudgetExceptionStore(items={}, order=[])


@dataclass
class CachedBudgetExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetExceptionStore
    entries: dict[str, BudgetException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetException]:
        return self.inner.list()


def new_cached_budget_exception_store(
    inner: MemoryBudgetExceptionStore,
    ttl: int,
    clock: Clock,
) -> BudgetExceptionStore:
    return CachedBudgetExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetExceptionQuery:
    """Selects budget exceptions. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetException]) -> list[BudgetException]:
        matched: list[BudgetException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_exceptions(store: BudgetExceptionStore, query: BudgetExceptionQuery) -> list[BudgetException]:
    return query.apply(store.list())


class BudgetExceptionModifier(Protocol):
    """One step of the budget exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetException, value: float) -> float: ...


@dataclass
class RoundingBudgetExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBudgetExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBudgetExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBudgetExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetExceptionEngine:
    """Runs the budget exception steps in order and keeps a trace of each."""

    steps: list[BudgetExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetException) -> float:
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

    def evaluate_all(self, items: list[BudgetException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_exception_engine(flags: Registry) -> BudgetExceptionEngine:
    return BudgetExceptionEngine(
        steps=[RoundingBudgetExceptionAdjuster(step=0.1), CapBudgetExceptionAdjuster(cap=46090.0), TieredBudgetExceptionAdjuster(bounds=[5692.0, 7509.0, 7528.0], rates=[1.14, 1.05, 0.83]), FlaggedBudgetExceptionAdjuster(flags=flags, flag="budget-exception-regional", percent=9.3)],
        trace=[],
        floor=1.4,
        ceiling=23545.4,
    )


@dataclass
class BudgetExceptionView:
    """How screens and exports show a budget exception."""

    code_text: str
    name: str
    drift: str
    discount_text: str
    country: str
    external_ref: str
    bytes_scanned: str
    status_label: str


def to_budget_exception_view(item: BudgetException) -> BudgetExceptionView:
    return BudgetExceptionView(
        code_text=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        discount_text=format(item.discount, ".2f"),
        country=item.country,
        external_ref=item.external_ref,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_budget_exception_views(items: list[BudgetException]) -> list[BudgetExceptionView]:
    views: list[BudgetExceptionView] = []
    for item in items:
        views.append(to_budget_exception_view(item))
    return views


def sum_budget_exception_view(view: BudgetExceptionView) -> float:
    parsed_drift = float(view.drift)
    parsed_discount = float(view.discount_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_drift + parsed_discount + float(parsed_bytes_scanned)


@dataclass
class BudgetExceptionService:
    """Moves budget exceptions through their life cycle and keeps a journal of what it did."""

    store: BudgetExceptionStore
    validator: BudgetExceptionValidator
    clock: Clock
    journal: list[str]
    engine: BudgetExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget exception {code} not found")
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


def new_budget_exception_service(
    store: BudgetExceptionStore,
    clock: Clock,
    flags: Registry,
) -> BudgetExceptionService:
    return BudgetExceptionService(
        store=store,
        validator=default_budget_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_exception_engine(flags),
    )


def budget_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66738.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66738.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def budget_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
