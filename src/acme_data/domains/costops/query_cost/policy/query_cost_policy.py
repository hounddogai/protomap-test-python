"""Query cost policies: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostPolicyStatus(StrEnum):
    """Where a query cost policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostPolicy:
    """A query cost policy as the query cost team keeps it."""

    code: str
    label: str
    owner_id: str
    drift: float
    rate: float
    country: str
    owner_team: str
    summary: str
    capacity: int
    schema_version: int
    floor_value: float
    status: QueryCostPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostPolicyStatus) -> bool:
        match self.status:
            case QueryCostPolicyStatus.DRAFT:
                return next_ == QueryCostPolicyStatus.SUSPENDED
            case QueryCostPolicyStatus.PENDING:
                return next_ == QueryCostPolicyStatus.ACTIVE or next_ == QueryCostPolicyStatus.SUSPENDED
            case QueryCostPolicyStatus.ACTIVE:
                return next_ == QueryCostPolicyStatus.SUSPENDED or next_ == QueryCostPolicyStatus.CLOSED
            case QueryCostPolicyStatus.SUSPENDED:
                match next_:
                    case QueryCostPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.capacity) + float(self.schema_version), 2)

    def copy(self) -> QueryCostPolicy:
        return QueryCostPolicy(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            drift=self.drift,
            rate=self.rate,
            country=self.country,
            owner_team=self.owner_team,
            summary=self.summary,
            capacity=self.capacity,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_query_cost_policy(code: str, label: str) -> QueryCostPolicy:
    """Starts a query cost policy in status draft."""
    return QueryCostPolicy(
        code=code,
        label=label,
        owner_id="",
        drift=0.0,
        rate=0.0,
        country="",
        owner_team="",
        summary="",
        capacity=0,
        schema_version=0,
        floor_value=0.0,
        status=QueryCostPolicyStatus.DRAFT,
    )


class QueryCostPolicyRule(Protocol):
    """A rule a query cost policy must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostPolicy) -> list[str]: ...


@dataclass
class QueryCostPolicyDriftRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostPolicy) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class QueryCostPolicyRequiredCodeRule:
    message: str

    def check(self, item: QueryCostPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPolicySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostPolicy) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class QueryCostPolicyRequiredCountryRule:
    message: str

    def check(self, item: QueryCostPolicy) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostPolicyValidator:
    """Runs every rule of a query cost policy."""

    rules: list[QueryCostPolicyRule]

    def validate(self, item: QueryCostPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_policy_validator() -> QueryCostPolicyValidator:
    return QueryCostPolicyValidator(
        rules=[QueryCostPolicyDriftRangeRule(min=2.4, max=4055.8), QueryCostPolicyRequiredCodeRule(message="query cost policy needs a value"), QueryCostPolicySchemaVersionRangeRule(min=32, max=120), QueryCostPolicyRequiredCountryRule(message="query cost policy needs this field")],
    )


class QueryCostPolicyStore(Protocol):
    """Keeps query cost policies by code."""

    def find(self, code: str) -> QueryCostPolicy | None: ...

    def save(self, item: QueryCostPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostPolicy]: ...


@dataclass
class MemoryQueryCostPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostPolicy]
    order: list[str]

    def find(self, code: str) -> QueryCostPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostPolicy) -> None:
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

    def list(self) -> list[QueryCostPolicy]:
        out: list[QueryCostPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_policy_store() -> QueryCostPolicyStore:
    return MemoryQueryCostPolicyStore(items={}, order=[])


@dataclass
class CachedQueryCostPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostPolicyStore
    entries: dict[str, QueryCostPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostPolicy]:
        return self.inner.list()


def new_cached_query_cost_policy_store(
    inner: MemoryQueryCostPolicyStore,
    ttl: int,
    clock: Clock,
) -> QueryCostPolicyStore:
    return CachedQueryCostPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostPolicyQuery:
    """Selects query cost policies. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostPolicy]) -> list[QueryCostPolicy]:
        matched: list[QueryCostPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_policies(store: QueryCostPolicyStore, query: QueryCostPolicyQuery) -> list[QueryCostPolicy]:
    return query.apply(store.list())


@dataclass
class QueryCostPolicyReport:
    """Totals of query cost policies by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_query_cost_policy_report(title: str, items: list[QueryCostPolicy], clock: Clock) -> QueryCostPolicyReport:
    groups: dict[str, list[QueryCostPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return QueryCostPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43132.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43132.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_query_cost_policy_code(code: str) -> str:
    """Puts a query cost policy code in its canonical QCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCP-"):
        return clean
    return f"QCP-{clean.replace(' ', '-')}"


def merge_query_cost_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
