"""Query plan manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanManifestStatus(StrEnum):
    """Where a query plan manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanManifest:
    """A query plan manifest. Its code is unique within a tenant."""

    code: str
    label: str
    locale: str
    attempts: int
    limit: int
    owner_team: str
    accuracy: float
    status: QueryPlanManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanManifestStatus) -> bool:
        match self.status:
            case QueryPlanManifestStatus.PLANNED:
                return next_ == QueryPlanManifestStatus.CANCELLED
            case QueryPlanManifestStatus.SCHEDULED:
                return next_ == QueryPlanManifestStatus.CANCELLED
            case QueryPlanManifestStatus.IN_PROGRESS:
                return next_ == QueryPlanManifestStatus.COMPLETED or next_ == QueryPlanManifestStatus.CANCELLED
            case QueryPlanManifestStatus.COMPLETED:
                match next_:
                    case QueryPlanManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.attempts) * self.accuracy, 2)

    def copy(self) -> QueryPlanManifest:
        return QueryPlanManifest(
            code=self.code,
            label=self.label,
            locale=self.locale,
            attempts=self.attempts,
            limit=self.limit,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_query_plan_manifest(code: str, label: str) -> QueryPlanManifest:
    """Starts a query plan manifest in status planned."""
    return QueryPlanManifest(
        code=code,
        label=label,
        locale="",
        attempts=0,
        limit=0,
        owner_team="",
        accuracy=0.0,
        status=QueryPlanManifestStatus.PLANNED,
    )


class QueryPlanManifestRule(Protocol):
    """A rule a query plan manifest must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanManifest) -> list[str]: ...


@dataclass
class QueryPlanManifestCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanManifestRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanManifestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: QueryPlanManifest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanManifestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanManifest) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanManifestAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: QueryPlanManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is not allowed"]
        return []


@dataclass
class QueryPlanManifestValidator:
    """Runs every rule of a query plan manifest."""

    rules: list[QueryPlanManifestRule]

    def validate(self, item: QueryPlanManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_manifest_validator() -> QueryPlanManifestValidator:
    return QueryPlanManifestValidator(
        rules=[QueryPlanManifestCodeLengthRule(max_length=86400), QueryPlanManifestRequiredLabelRule(message="query plan manifest needs a value"), QueryPlanManifestOwnerTeamLengthRule(max_length=16), QueryPlanManifestAttemptsRangeRule(min=1000, max=86400), QueryPlanManifestAllowedOwnerTeamRule(allowed=["rolling", "weighted"])],
    )


class QueryPlanManifestStore(Protocol):
    """Keeps query plan manifests by code."""

    def find(self, code: str) -> QueryPlanManifest | None: ...

    def save(self, item: QueryPlanManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanManifest]: ...


@dataclass
class MemoryQueryPlanManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanManifest]
    order: list[str]

    def find(self, code: str) -> QueryPlanManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanManifest) -> None:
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

    def list(self) -> list[QueryPlanManifest]:
        out: list[QueryPlanManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_manifest_store() -> QueryPlanManifestStore:
    return MemoryQueryPlanManifestStore(items={}, order=[])


@dataclass
class CachedQueryPlanManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanManifestStore
    entries: dict[str, QueryPlanManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanManifest]:
        return self.inner.list()


def new_cached_query_plan_manifest_store(
    inner: MemoryQueryPlanManifestStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanManifestStore:
    return CachedQueryPlanManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanManifestQuery:
    """Selects query plan manifests. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanManifest]) -> list[QueryPlanManifest]:
        matched: list[QueryPlanManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_manifests(
    store: QueryPlanManifestStore,
    query: QueryPlanManifestQuery,
) -> list[QueryPlanManifest]:
    return query.apply(store.list())


class QueryPlanManifestModifier(Protocol):
    """One step of the query plan manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanManifest, value: float) -> float: ...


@dataclass
class CapQueryPlanManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQueryPlanManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleQueryPlanManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: QueryPlanManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanManifestEngine:
    """Runs the query plan manifest steps in order and keeps a trace of each."""

    steps: list[QueryPlanManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanManifest) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[QueryPlanManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_manifest_engine() -> QueryPlanManifestEngine:
    return QueryPlanManifestEngine(
        steps=[CapQueryPlanManifestAdjuster(cap=43511.0), RoundingQueryPlanManifestAdjuster(step=0.1), LocaleQueryPlanManifestAdjuster(factors={"east": 1.35, "south": 1.01})],
        trace=[],
        floor=3.1,
        ceiling=26595.8,
    )


@dataclass
class QueryPlanManifestView:
    """How screens and exports show a query plan manifest."""

    code: str
    label: str
    locale: str
    attempts: str
    limit_text: str
    owner_team: str
    accuracy: str
    status_label: str


def to_query_plan_manifest_view(item: QueryPlanManifest) -> QueryPlanManifestView:
    return QueryPlanManifestView(
        code=item.code,
        label=truncate(item.label, 64),
        locale=item.locale,
        attempts=str(item.attempts),
        limit_text=str(item.limit),
        owner_team=item.owner_team,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_manifest_views(items: list[QueryPlanManifest]) -> list[QueryPlanManifestView]:
    views: list[QueryPlanManifestView] = []
    for item in items:
        views.append(to_query_plan_manifest_view(item))
    return views


def sum_query_plan_manifest_view(view: QueryPlanManifestView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_limit = int(view.limit_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_attempts) + float(parsed_limit) + parsed_accuracy


@dataclass
class QueryPlanManifestReport:
    """Totals of query plan manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_query_plan_manifest_report(
    title: str,
    items: list[QueryPlanManifest],
    clock: Clock,
) -> QueryPlanManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanManifestManager:
    """Moves query plan manifests through their life cycle and keeps a journal of what it did."""

    store: QueryPlanManifestStore
    validator: QueryPlanManifestValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan manifest {code} not found")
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


def new_query_plan_manifest_manager(store: QueryPlanManifestStore, clock: Clock) -> QueryPlanManifestManager:
    return QueryPlanManifestManager(
        store=store,
        validator=default_query_plan_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_manifest_engine(),
    )


def normalize_query_plan_manifest_code(code: str) -> str:
    """Puts a query plan manifest code in its canonical QPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPM-"):
        return clean
    return f"QPM-{clean.replace(' ', '-')}"


def query_plan_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
