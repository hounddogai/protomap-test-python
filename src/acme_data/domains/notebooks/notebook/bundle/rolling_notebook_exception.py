"""Rolling notebook exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class RollingNotebookExceptionStatus(StrEnum):
    """Where a rolling notebook exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingNotebookException:
    """A rolling notebook exception. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    title: str
    window_days: int
    visible: bool
    quantity: int
    drift: float
    ratio: float
    notes: str
    status: RollingNotebookExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingNotebookExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingNotebookExceptionStatus) -> bool:
        match self.status:
            case RollingNotebookExceptionStatus.CREATED:
                return next_ == RollingNotebookExceptionStatus.PUBLISHED
            case RollingNotebookExceptionStatus.VALIDATED:
                return next_ == RollingNotebookExceptionStatus.RETIRED
            case RollingNotebookExceptionStatus.PUBLISHED:
                return next_ == RollingNotebookExceptionStatus.RETIRED
        return False

    def move_to(self, next_: RollingNotebookExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling notebook exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling notebook exception'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.window_days) * self.rate, 2)

    def copy(self) -> RollingNotebookException:
        return RollingNotebookException(
            code=self.code,
            name=self.name,
            rate=self.rate,
            title=self.title,
            window_days=self.window_days,
            visible=self.visible,
            quantity=self.quantity,
            drift=self.drift,
            ratio=self.ratio,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_notebook_exception(code: str, name: str) -> RollingNotebookException:
    """Starts a rolling notebook exception in status created."""
    return RollingNotebookException(
        code=code,
        name=name,
        rate=0.0,
        title="",
        window_days=0,
        visible=False,
        quantity=0,
        drift=0.0,
        ratio=0.0,
        notes="",
        status=RollingNotebookExceptionStatus.CREATED,
    )


class RollingNotebookExceptionRule(Protocol):
    """A rule a rolling notebook exception must pass. Check returns its problems, or none."""

    def check(self, item: RollingNotebookException) -> list[str]: ...


@dataclass
class RollingNotebookExceptionCodeLengthRule:
    max_length: int

    def check(self, item: RollingNotebookException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingNotebookExceptionRequiredCodeRule:
    message: str

    def check(self, item: RollingNotebookException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingNotebookExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingNotebookException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class RollingNotebookExceptionValidator:
    """Runs every rule of a rolling notebook exception."""

    rules: list[RollingNotebookExceptionRule]

    def validate(self, item: RollingNotebookException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingNotebookException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingNotebookException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_notebook_exception_validator() -> RollingNotebookExceptionValidator:
    return RollingNotebookExceptionValidator(
        rules=[RollingNotebookExceptionCodeLengthRule(max_length=120), RollingNotebookExceptionRequiredCodeRule(message="rolling notebook exception needs this field"), RollingNotebookExceptionAllowedCodeRule(allowed=[])],
    )


class RollingNotebookExceptionStore(Protocol):
    """Keeps rolling notebook exceptions by code."""

    def find(self, code: str) -> RollingNotebookException | None: ...

    def save(self, item: RollingNotebookException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingNotebookException]: ...


@dataclass
class MemoryRollingNotebookExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingNotebookException]
    order: list[str]

    def find(self, code: str) -> RollingNotebookException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingNotebookException) -> None:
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

    def list(self) -> list[RollingNotebookException]:
        out: list[RollingNotebookException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_notebook_exception_store() -> RollingNotebookExceptionStore:
    return MemoryRollingNotebookExceptionStore(items={}, order=[])


@dataclass
class CachedRollingNotebookExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingNotebookExceptionStore
    entries: dict[str, RollingNotebookException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingNotebookException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingNotebookException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingNotebookException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingNotebookException]:
        return self.inner.list()


def new_cached_rolling_notebook_exception_store(
    inner: MemoryRollingNotebookExceptionStore,
    ttl: int,
    clock: Clock,
) -> RollingNotebookExceptionStore:
    return CachedRollingNotebookExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingNotebookExceptionQuery:
    """Selects rolling notebook exceptions. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingNotebookException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingNotebookException]) -> list[RollingNotebookException]:
        matched: list[RollingNotebookException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_notebook_exceptions(
    store: RollingNotebookExceptionStore,
    query: RollingNotebookExceptionQuery,
) -> list[RollingNotebookException]:
    return query.apply(store.list())


class RollingNotebookExceptionFactor(Protocol):
    """One step of the rolling notebook exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingNotebookException, value: float) -> float: ...


@dataclass
class FlaggedRollingNotebookExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingNotebookException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRollingNotebookExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingNotebookException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingNotebookExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingNotebookException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingNotebookExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingNotebookException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingNotebookExceptionEngine:
    """Runs the rolling notebook exception steps in order and keeps a trace of each."""

    steps: list[RollingNotebookExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingNotebookException) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingNotebookException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_notebook_exception_engine(flags: Registry) -> RollingNotebookExceptionEngine:
    return RollingNotebookExceptionEngine(
        steps=[FlaggedRollingNotebookExceptionAdjuster(flags=flags, flag="rolling-notebook-exception-legacy", percent=8.7), NameRollingNotebookExceptionAdjuster(factors={"retail": 1.35}), PercentRollingNotebookExceptionAdjuster(percent=13.2), TieredRollingNotebookExceptionAdjuster(bounds=[631.0, 6493.0, 9163.0], rates=[1.14, 1.13, 0.92])],
        trace=[],
        floor=2.4,
        ceiling=42657.0,
    )


@dataclass
class RollingNotebookExceptionView:
    """How screens and exports show a rolling notebook exception."""

    code: str
    name: str
    rate: str
    title: str
    window_days: str
    visible: str
    quantity: str
    drift_text: str
    ratio: str
    notes: str
    status_label: str


def to_rolling_notebook_exception_view(item: RollingNotebookException) -> RollingNotebookExceptionView:
    return RollingNotebookExceptionView(
        code=item.code,
        name=item.name,
        rate=format(item.rate, ".2f"),
        title=truncate(item.title, 40),
        window_days=str(item.window_days),
        visible=f"{item.visible}",
        quantity=str(item.quantity),
        drift_text=format(item.drift, ".2f"),
        ratio=format(item.ratio, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_notebook_exception_views(
    items: list[RollingNotebookException],
) -> list[RollingNotebookExceptionView]:
    views: list[RollingNotebookExceptionView] = []
    for item in items:
        views.append(to_rolling_notebook_exception_view(item))
    return views


def sum_rolling_notebook_exception_view(view: RollingNotebookExceptionView) -> float:
    parsed_rate = float(view.rate)
    parsed_window_days = int(view.window_days)
    parsed_quantity = int(view.quantity)
    return parsed_rate + float(parsed_window_days) + float(parsed_quantity)


@dataclass
class RollingNotebookExceptionWorkflow:
    """Moves rolling notebook exceptions through their life cycle and keeps a journal of what it did."""

    store: RollingNotebookExceptionStore
    validator: RollingNotebookExceptionValidator
    clock: Clock
    journal: list[str]
    engine: RollingNotebookExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling notebook exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingNotebookExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling notebook exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingNotebookExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling notebook exception {code} not found")
        result = self.engine.compute(item)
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


def new_rolling_notebook_exception_workflow(
    store: RollingNotebookExceptionStore,
    clock: Clock,
    flags: Registry,
) -> RollingNotebookExceptionWorkflow:
    return RollingNotebookExceptionWorkflow(
        store=store,
        validator=default_rolling_notebook_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_notebook_exception_engine(flags),
    )


def rolling_notebook_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38559.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38559.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_notebook_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
