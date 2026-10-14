"""Connector audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorAuditStatus(StrEnum):
    """Where a connector audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConnectorAudit:
    """The record of a connector audit and its current status."""

    code: str
    title: str
    cost: float
    reviewer: str
    budget: float
    timezone: str
    discount: float
    duration_minutes: int
    retries: int
    status: ConnectorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConnectorAuditStatus) -> bool:
        match self.status:
            case ConnectorAuditStatus.PROPOSED:
                return next_ == ConnectorAuditStatus.REJECTED
            case ConnectorAuditStatus.APPROVED:
                return next_ == ConnectorAuditStatus.REJECTED or next_ == ConnectorAuditStatus.WITHDRAWN
            case ConnectorAuditStatus.REJECTED:
                match next_:
                    case ConnectorAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.discount - float(self.duration_minutes), 2)

    def copy(self) -> ConnectorAudit:
        return ConnectorAudit(
            code=self.code,
            title=self.title,
            cost=self.cost,
            reviewer=self.reviewer,
            budget=self.budget,
            timezone=self.timezone,
            discount=self.discount,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_audit(code: str, title: str) -> ConnectorAudit:
    """Starts a connector audit in status proposed."""
    return ConnectorAudit(
        code=code,
        title=title,
        cost=0.0,
        reviewer="",
        budget=0.0,
        timezone="",
        discount=0.0,
        duration_minutes=0,
        retries=0,
        status=ConnectorAuditStatus.PROPOSED,
    )


class ConnectorAuditRule(Protocol):
    """A rule a connector audit must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorAudit) -> list[str]: ...


@dataclass
class ConnectorAuditDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorAudit) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ConnectorAuditRequiredCodeRule:
    message: str

    def check(self, item: ConnectorAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAuditCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorAuditAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ConnectorAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is below minimum"]
        return []


@dataclass
class ConnectorAuditValidator:
    """Runs every rule of a connector audit."""

    rules: list[ConnectorAuditRule]

    def validate(self, item: ConnectorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_audit_validator() -> ConnectorAuditValidator:
    return ConnectorAuditValidator(
        rules=[ConnectorAuditDiscountRangeRule(min=0.3, max=388.4), ConnectorAuditRequiredCodeRule(message="connector audit needs this field"), ConnectorAuditCodePrefixRule(prefix="REF"), ConnectorAuditAllowedTimezoneRule(allowed=["batched"])],
    )


class ConnectorAuditStore(Protocol):
    """Keeps connector audits by code."""

    def find(self, code: str) -> ConnectorAudit | None: ...

    def save(self, item: ConnectorAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorAudit]: ...


@dataclass
class MemoryConnectorAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorAudit]
    order: list[str]

    def find(self, code: str) -> ConnectorAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorAudit) -> None:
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

    def list(self) -> list[ConnectorAudit]:
        out: list[ConnectorAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_audit_store() -> ConnectorAuditStore:
    return MemoryConnectorAuditStore(items={}, order=[])


@dataclass
class CachedConnectorAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorAuditStore
    entries: dict[str, ConnectorAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorAudit]:
        return self.inner.list()


def new_cached_connector_audit_store(
    inner: MemoryConnectorAuditStore,
    ttl: int,
    clock: Clock,
) -> ConnectorAuditStore:
    return CachedConnectorAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorAuditQuery:
    """Selects connector audits. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorAudit]) -> list[ConnectorAudit]:
        matched: list[ConnectorAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_audits(store: ConnectorAuditStore, query: ConnectorAuditQuery) -> list[ConnectorAudit]:
    return query.apply(store.list())


class ConnectorAuditAdjuster(Protocol):
    """One step of the connector audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorAudit, value: float) -> float: ...


@dataclass
class MinimumConnectorAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConnectorAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedConnectorAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorAuditEngine:
    """Runs the connector audit steps in order and keeps a trace of each."""

    steps: list[ConnectorAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorAudit) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_audit_engine(flags: Registry) -> ConnectorAuditEngine:
    return ConnectorAuditEngine(
        steps=[MinimumConnectorAuditAdjuster(minimum=36.8), PercentConnectorAuditAdjuster(percent=7.9), FlaggedConnectorAuditAdjuster(flags=flags, flag="connector-audit-rolling", percent=7.1)],
        trace=[],
        floor=4.7,
        ceiling=55497.0,
    )


@dataclass
class ConnectorAuditView:
    """How screens and exports show a connector audit."""

    code: str
    title_text: str
    cost: str
    reviewer: str
    budget: str
    timezone: str
    discount: str
    duration_minutes: str
    retries: str
    status_label: str


def to_connector_audit_view(item: ConnectorAudit) -> ConnectorAuditView:
    return ConnectorAuditView(
        code=item.code,
        title_text=item.title,
        cost=format(item.cost, ".2f"),
        reviewer=item.reviewer,
        budget=format(item.budget, ".2f"),
        timezone=item.timezone,
        discount=format(item.discount, ".2f"),
        duration_minutes=str(item.duration_minutes),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_connector_audit_views(items: list[ConnectorAudit]) -> list[ConnectorAuditView]:
    views: list[ConnectorAuditView] = []
    for item in items:
        views.append(to_connector_audit_view(item))
    return views


def sum_connector_audit_view(view: ConnectorAuditView) -> float:
    parsed_cost = float(view.cost)
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    return parsed_cost + parsed_budget + parsed_discount


@dataclass
class ConnectorAuditWorkflow:
    """Moves connector audits through their life cycle and keeps a journal of what it did."""

    store: ConnectorAuditStore
    validator: ConnectorAuditValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector audit {code} not found")
        result = self.engine.run(item)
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


def new_connector_audit_workflow(
    store: ConnectorAuditStore,
    clock: Clock,
    flags: Registry,
) -> ConnectorAuditWorkflow:
    return ConnectorAuditWorkflow(
        store=store,
        validator=default_connector_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_audit_engine(flags),
    )


def connector_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_audit(score: float) -> str:
    """Names the band a connector audit score falls in."""
    if score < 5.4:
        return "elevated"
    if score < 76.9:
        return "medium"
    return "low"


def probe_connector_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_connector_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
