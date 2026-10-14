"""Query cost audits: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryCostAuditStatus(StrEnum):
    """Where a query cost audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostAudit:
    """The record of a query cost audit and its current status."""

    code: str
    title: str
    description: str
    schema_version: int
    contact_email: str
    status: QueryCostAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostAuditStatus) -> bool:
        match self.status:
            case QueryCostAuditStatus.REQUESTED:
                match next_:
                    case QueryCostAuditStatus.GRANTED | QueryCostAuditStatus.REVOKED:
                        return True
                return False
            case QueryCostAuditStatus.GRANTED:
                return next_ == QueryCostAuditStatus.REVOKED or next_ == QueryCostAuditStatus.EXPIRED
            case QueryCostAuditStatus.REVOKED:
                return next_ == QueryCostAuditStatus.EXPIRED
        return False

    def move_to(self, next_: QueryCostAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> QueryCostAudit:
        return QueryCostAudit(
            code=self.code,
            title=self.title,
            description=self.description,
            schema_version=self.schema_version,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_audit(code: str, title: str) -> QueryCostAudit:
    """Starts a query cost audit in status requested."""
    return QueryCostAudit(
        code=code,
        title=title,
        description="",
        schema_version=0,
        contact_email="",
        status=QueryCostAuditStatus.REQUESTED,
    )


class QueryCostAuditRule(Protocol):
    """A rule a query cost audit must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostAudit) -> list[str]: ...


@dataclass
class QueryCostAuditTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAuditDescriptionLengthRule:
    max_length: int

    def check(self, item: QueryCostAudit) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAuditRequiredContactEmailRule:
    message: str

    def check(self, item: QueryCostAudit) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostAuditRequiredCodeRule:
    message: str

    def check(self, item: QueryCostAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostAuditCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAuditAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QueryCostAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class QueryCostAuditValidator:
    """Runs every rule of a query cost audit."""

    rules: list[QueryCostAuditRule]

    def validate(self, item: QueryCostAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_audit_validator() -> QueryCostAuditValidator:
    return QueryCostAuditValidator(
        rules=[QueryCostAuditTitleLengthRule(max_length=16), QueryCostAuditDescriptionLengthRule(max_length=32), QueryCostAuditRequiredContactEmailRule(message="query cost audit needs a value"), QueryCostAuditRequiredCodeRule(message="query cost audit needs a value"), QueryCostAuditCodeLengthRule(max_length=255), QueryCostAuditAllowedTitleRule(allowed=[])],
    )


class QueryCostAuditStore(Protocol):
    """Keeps query cost audits by code."""

    def find(self, code: str) -> QueryCostAudit | None: ...

    def save(self, item: QueryCostAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostAudit]: ...


@dataclass
class MemoryQueryCostAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostAudit]
    order: list[str]

    def find(self, code: str) -> QueryCostAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostAudit) -> None:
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

    def list(self) -> list[QueryCostAudit]:
        out: list[QueryCostAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_audit_store() -> QueryCostAuditStore:
    return MemoryQueryCostAuditStore(items={}, order=[])


@dataclass
class CachedQueryCostAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostAuditStore
    entries: dict[str, QueryCostAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostAudit]:
        return self.inner.list()


def new_cached_query_cost_audit_store(
    inner: MemoryQueryCostAuditStore,
    ttl: int,
    clock: Clock,
) -> QueryCostAuditStore:
    return CachedQueryCostAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostAuditQuery:
    """Selects query cost audits. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostAudit]) -> list[QueryCostAudit]:
        matched: list[QueryCostAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_audits(store: QueryCostAuditStore, query: QueryCostAuditQuery) -> list[QueryCostAudit]:
    return query.apply(store.list())


class QueryCostAuditFactor(Protocol):
    """One step of the query cost audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostAudit, value: float) -> float: ...


@dataclass
class TitleQueryCostAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQueryCostAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredQueryCostAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQueryCostAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryCostAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQueryCostAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostAuditEngine:
    """Runs the query cost audit steps in order and keeps a trace of each."""

    steps: list[QueryCostAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostAudit) -> float:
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

    def evaluate_all(self, items: list[QueryCostAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_audit_engine(flags: Registry) -> QueryCostAuditEngine:
    return QueryCostAuditEngine(
        steps=[TitleQueryCostAuditAdjuster(factors={"south": 1.24}), MinimumQueryCostAuditAdjuster(minimum=44.2), TieredQueryCostAuditAdjuster(bounds=[516.0, 2875.0, 3065.0, 4954.0], rates=[0.86, 1.04, 1.16, 0.87]), FlaggedQueryCostAuditAdjuster(flags=flags, flag="query-cost-audit-batched", percent=0.2), RoundingQueryCostAuditAdjuster(step=0.05), PercentQueryCostAuditAdjuster(percent=-17.6)],
        trace=[],
        floor=4.0,
        ceiling=99566.6,
    )


@dataclass
class QueryCostAuditCoordinator:
    """Moves query cost audits through their life cycle and keeps a journal of what it did."""

    store: QueryCostAuditStore
    validator: QueryCostAuditValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost audit {code} not found")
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


def new_query_cost_audit_coordinator(
    store: QueryCostAuditStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostAuditCoordinator:
    return QueryCostAuditCoordinator(
        store=store,
        validator=default_query_cost_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_audit_engine(flags),
    )


def probe_query_cost_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_query_cost_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
