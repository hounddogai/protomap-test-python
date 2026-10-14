"""Query cost preferences: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryCostPreferenceStatus(StrEnum):
    """Where a query cost preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostPreference:
    """The record of a query cost preference and its current status."""

    code: str
    title: str
    notes: str
    description: str
    ratio: float
    currency: str
    capacity: int
    external_ref: str
    status: QueryCostPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostPreferenceStatus) -> bool:
        match self.status:
            case QueryCostPreferenceStatus.REQUESTED:
                return next_ == QueryCostPreferenceStatus.GRANTED
            case QueryCostPreferenceStatus.GRANTED:
                return next_ == QueryCostPreferenceStatus.REVOKED or next_ == QueryCostPreferenceStatus.EXPIRED
            case QueryCostPreferenceStatus.REVOKED:
                match next_:
                    case QueryCostPreferenceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost preference'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.ratio - float(self.capacity), 2)

    def copy(self) -> QueryCostPreference:
        return QueryCostPreference(
            code=self.code,
            title=self.title,
            notes=self.notes,
            description=self.description,
            ratio=self.ratio,
            currency=self.currency,
            capacity=self.capacity,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_preference(code: str, title: str) -> QueryCostPreference:
    """Starts a query cost preference in status requested."""
    return QueryCostPreference(
        code=code,
        title=title,
        notes="",
        description="",
        ratio=0.0,
        currency="",
        capacity=0,
        external_ref="",
        status=QueryCostPreferenceStatus.REQUESTED,
    )


class QueryCostPreferenceRule(Protocol):
    """A rule a query cost preference must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostPreference) -> list[str]: ...


@dataclass
class QueryCostPreferenceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostPreference) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class QueryCostPreferenceRequiredCodeRule:
    message: str

    def check(self, item: QueryCostPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPreferenceRequiredTitleRule:
    message: str

    def check(self, item: QueryCostPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostPreferenceAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: QueryCostPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class QueryCostPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostPreferenceValidator:
    """Runs every rule of a query cost preference."""

    rules: list[QueryCostPreferenceRule]

    def validate(self, item: QueryCostPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_preference_validator() -> QueryCostPreferenceValidator:
    return QueryCostPreferenceValidator(
        rules=[QueryCostPreferenceCapacityRangeRule(min=80, max=120), QueryCostPreferenceRequiredCodeRule(message="query cost preference needs a value"), QueryCostPreferenceRequiredTitleRule(message="query cost preference needs this field"), QueryCostPreferenceTitleLengthRule(max_length=255), QueryCostPreferenceAllowedDescriptionRule(allowed=["capped"]), QueryCostPreferenceCodePrefixRule(prefix="X")],
    )


class QueryCostPreferenceStore(Protocol):
    """Keeps query cost preferences by code."""

    def find(self, code: str) -> QueryCostPreference | None: ...

    def save(self, item: QueryCostPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostPreference]: ...


@dataclass
class MemoryQueryCostPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostPreference]
    order: list[str]

    def find(self, code: str) -> QueryCostPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostPreference) -> None:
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

    def list(self) -> list[QueryCostPreference]:
        out: list[QueryCostPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_preference_store() -> QueryCostPreferenceStore:
    return MemoryQueryCostPreferenceStore(items={}, order=[])


@dataclass
class CachedQueryCostPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostPreferenceStore
    entries: dict[str, QueryCostPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostPreference]:
        return self.inner.list()


def new_cached_query_cost_preference_store(
    inner: MemoryQueryCostPreferenceStore,
    ttl: int,
    clock: Clock,
) -> QueryCostPreferenceStore:
    return CachedQueryCostPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostPreferenceQuery:
    """Selects query cost preferences. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostPreference]) -> list[QueryCostPreference]:
        matched: list[QueryCostPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_preferences(
    store: QueryCostPreferenceStore,
    query: QueryCostPreferenceQuery,
) -> list[QueryCostPreference]:
    return query.apply(store.list())


class QueryCostPreferenceAdjuster(Protocol):
    """One step of the query cost preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostPreference, value: float) -> float: ...


@dataclass
class TitleQueryCostPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQueryCostPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryCostPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedQueryCostPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryCostPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryCostPreferenceEngine:
    """Runs the query cost preference steps in order and keeps a trace of each."""

    steps: list[QueryCostPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostPreference) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[QueryCostPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_preference_engine(flags: Registry) -> QueryCostPreferenceEngine:
    return QueryCostPreferenceEngine(
        steps=[TitleQueryCostPreferenceAdjuster(factors={"west": 0.94, "central": 1.31}), RoundingQueryCostPreferenceAdjuster(step=0.05), PercentQueryCostPreferenceAdjuster(percent=-22.5), MinimumQueryCostPreferenceAdjuster(minimum=20.8), FlaggedQueryCostPreferenceAdjuster(flags=flags, flag="query-cost-preference-legacy", percent=2.1), CapQueryCostPreferenceAdjuster(cap=41216.0)],
        trace=[],
        floor=0.6,
        ceiling=5335.5,
    )


@dataclass
class QueryCostPreferenceView:
    """How screens and exports show a query cost preference."""

    code: str
    title: str
    notes_text: str
    description: str
    ratio: str
    currency: str
    capacity: str
    external_ref_text: str
    status_label: str


def to_query_cost_preference_view(item: QueryCostPreference) -> QueryCostPreferenceView:
    return QueryCostPreferenceView(
        code=item.code,
        title=item.title,
        notes_text=truncate(item.notes, 120),
        description=item.description,
        ratio=format(item.ratio, ".2f"),
        currency=item.currency,
        capacity=str(item.capacity),
        external_ref_text=truncate(item.external_ref, 80),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_preference_views(items: list[QueryCostPreference]) -> list[QueryCostPreferenceView]:
    views: list[QueryCostPreferenceView] = []
    for item in items:
        views.append(to_query_cost_preference_view(item))
    return views


def sum_query_cost_preference_view(view: QueryCostPreferenceView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_capacity = int(view.capacity)
    return parsed_ratio + float(parsed_capacity)


@dataclass
class QueryCostPreferenceManager:
    """Moves query cost preferences through their life cycle and keeps a journal of what it did."""

    store: QueryCostPreferenceStore
    validator: QueryCostPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostPreferenceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostPreferenceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost preference {code} not found")
        result = self.engine.run(item)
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


def new_query_cost_preference_manager(
    store: QueryCostPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostPreferenceManager:
    return QueryCostPreferenceManager(
        store=store,
        validator=default_query_cost_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_preference_engine(flags),
    )


def normalize_query_cost_preference_code(code: str) -> str:
    """Puts a query cost preference code in its canonical QCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCP-"):
        return clean
    return f"QCP-{clean.replace(' ', '-')}"


def classify_query_cost_preference(score: float) -> str:
    """Names the band a query cost preference score falls in."""
    if score < 36.7:
        return "low"
    if score < 56.2:
        return "watch"
    return "ok"
