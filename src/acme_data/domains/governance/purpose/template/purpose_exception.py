"""Purpose exceptions: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PurposeExceptionStatus(StrEnum):
    """Where a purpose exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeException:
    """One purpose exception, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    limit: int
    weight: float
    summary: str
    status: PurposeExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeExceptionStatus) -> bool:
        match self.status:
            case PurposeExceptionStatus.IDLE:
                match next_:
                    case PurposeExceptionStatus.DRAINING | PurposeExceptionStatus.STOPPED:
                        return True
                return False
            case PurposeExceptionStatus.WARMING:
                match next_:
                    case PurposeExceptionStatus.DRAINING:
                        return True
                return False
            case PurposeExceptionStatus.READY:
                return next_ == PurposeExceptionStatus.DRAINING or next_ == PurposeExceptionStatus.STOPPED
            case PurposeExceptionStatus.DRAINING:
                match next_:
                    case PurposeExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'purpose exception'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight * float(self.limit), 2)

    def copy(self) -> PurposeException:
        return PurposeException(
            code=self.code,
            title=self.title,
            cost=self.cost,
            limit=self.limit,
            weight=self.weight,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_exception(code: str, title: str) -> PurposeException:
    """Starts a purpose exception in status idle."""
    return PurposeException(
        code=code,
        title=title,
        cost=0.0,
        limit=0,
        weight=0.0,
        summary="",
        status=PurposeExceptionStatus.IDLE,
    )


class PurposeExceptionRule(Protocol):
    """A rule a purpose exception must pass. Check returns its problems, or none."""

    def check(self, item: PurposeException) -> list[str]: ...


@dataclass
class PurposeExceptionCodeLengthRule:
    max_length: int

    def check(self, item: PurposeException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeExceptionAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PurposeException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class PurposeExceptionRequiredTitleRule:
    message: str

    def check(self, item: PurposeException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeExceptionValidator:
    """Runs every rule of a purpose exception."""

    rules: list[PurposeExceptionRule]

    def validate(self, item: PurposeException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_exception_validator() -> PurposeExceptionValidator:
    return PurposeExceptionValidator(
        rules=[PurposeExceptionCodeLengthRule(max_length=120), PurposeExceptionAllowedTitleRule(allowed=["rolling", "batched", "batched"]), PurposeExceptionRequiredTitleRule(message="purpose exception needs a value")],
    )


class PurposeExceptionStore(Protocol):
    """Keeps purpose exceptions by code."""

    def find(self, code: str) -> PurposeException | None: ...

    def save(self, item: PurposeException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeException]: ...


@dataclass
class MemoryPurposeExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeException]
    order: list[str]

    def find(self, code: str) -> PurposeException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeException) -> None:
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

    def list(self) -> list[PurposeException]:
        out: list[PurposeException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_exception_store() -> PurposeExceptionStore:
    return MemoryPurposeExceptionStore(items={}, order=[])


@dataclass
class CachedPurposeExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeExceptionStore
    entries: dict[str, PurposeException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeException]:
        return self.inner.list()


def new_cached_purpose_exception_store(
    inner: MemoryPurposeExceptionStore,
    ttl: int,
    clock: Clock,
) -> PurposeExceptionStore:
    return CachedPurposeExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeExceptionQuery:
    """Selects purpose exceptions. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeException]) -> list[PurposeException]:
        matched: list[PurposeException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_exceptions(store: PurposeExceptionStore, query: PurposeExceptionQuery) -> list[PurposeException]:
    return query.apply(store.list())


class PurposeExceptionModifier(Protocol):
    """One step of the purpose exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeException, value: float) -> float: ...


@dataclass
class RoundingPurposeExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeExceptionCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PurposeException, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentPurposeExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeExceptionEngine:
    """Runs the purpose exception steps in order and keeps a trace of each."""

    steps: list[PurposeExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeException) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PurposeException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_exception_engine() -> PurposeExceptionEngine:
    return PurposeExceptionEngine(
        steps=[RoundingPurposeExceptionAdjuster(step=0.5), PurposeExceptionCostOffsetAdjuster(weight=0.96), PercentPurposeExceptionAdjuster(percent=-12.2)],
        trace=[],
        floor=2.0,
        ceiling=96122.9,
    )


@dataclass
class PurposeExceptionView:
    """How screens and exports show a purpose exception."""

    code: str
    title: str
    cost: str
    limit_text: str
    weight: str
    summary: str
    status_label: str


def to_purpose_exception_view(item: PurposeException) -> PurposeExceptionView:
    return PurposeExceptionView(
        code=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        limit_text=str(item.limit),
        weight=format(item.weight, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_exception_views(items: list[PurposeException]) -> list[PurposeExceptionView]:
    views: list[PurposeExceptionView] = []
    for item in items:
        views.append(to_purpose_exception_view(item))
    return views


def sum_purpose_exception_view(view: PurposeExceptionView) -> float:
    parsed_cost = float(view.cost)
    parsed_limit = int(view.limit_text)
    parsed_weight = float(view.weight)
    return parsed_cost + float(parsed_limit) + parsed_weight


def purpose_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_purpose_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_exception_code(code: str) -> str:
    """Puts a purpose exception code in its canonical PE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PE-"):
        return clean
    return f"PE-{clean.replace(' ', '-')}"
