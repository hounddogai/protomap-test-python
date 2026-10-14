"""Connector policies: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ConnectorPolicyStatus(StrEnum):
    """Where a connector policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorPolicy:
    """The record of a connector policy and its current status."""

    code: str
    title: str
    batch_size: int
    rate: float
    ceiling: float
    status: ConnectorPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorPolicyStatus) -> bool:
        match self.status:
            case ConnectorPolicyStatus.NEW:
                match next_:
                    case ConnectorPolicyStatus.QUEUED | ConnectorPolicyStatus.DONE:
                        return True
                return False
            case ConnectorPolicyStatus.QUEUED:
                return next_ == ConnectorPolicyStatus.DONE
            case ConnectorPolicyStatus.RUNNING:
                return next_ == ConnectorPolicyStatus.FAILED
            case ConnectorPolicyStatus.DONE:
                match next_:
                    case ConnectorPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_volume(self) -> float:
        return round(self.rate - self.ceiling, 2)

    def copy(self) -> ConnectorPolicy:
        return ConnectorPolicy(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            rate=self.rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_policy(code: str, title: str) -> ConnectorPolicy:
    """Starts a connector policy in status new."""
    return ConnectorPolicy(
        code=code,
        title=title,
        batch_size=0,
        rate=0.0,
        ceiling=0.0,
        status=ConnectorPolicyStatus.NEW,
    )


class ConnectorPolicyRule(Protocol):
    """A rule a connector policy must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorPolicy) -> list[str]: ...


@dataclass
class ConnectorPolicyRequiredCodeRule:
    message: str

    def check(self, item: ConnectorPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorPolicyRateRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorPolicy) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ConnectorPolicyCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorPolicy) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ConnectorPolicyTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorPolicyCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorPolicyValidator:
    """Runs every rule of a connector policy."""

    rules: list[ConnectorPolicyRule]

    def validate(self, item: ConnectorPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_policy_validator() -> ConnectorPolicyValidator:
    return ConnectorPolicyValidator(
        rules=[ConnectorPolicyRequiredCodeRule(message="connector policy needs this field"), ConnectorPolicyRateRangeRule(min=5.1, max=4234.4), ConnectorPolicyCeilingRangeRule(min=6.2, max=2745.3), ConnectorPolicyTitleLengthRule(max_length=120), ConnectorPolicyCodePrefixRule(prefix="OPS")],
    )


class ConnectorPolicyStore(Protocol):
    """Keeps connector policies by code."""

    def find(self, code: str) -> ConnectorPolicy | None: ...

    def save(self, item: ConnectorPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorPolicy]: ...


@dataclass
class MemoryConnectorPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorPolicy]
    order: list[str]

    def find(self, code: str) -> ConnectorPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorPolicy) -> None:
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

    def list(self) -> list[ConnectorPolicy]:
        out: list[ConnectorPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_policy_store() -> ConnectorPolicyStore:
    return MemoryConnectorPolicyStore(items={}, order=[])


@dataclass
class CachedConnectorPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorPolicyStore
    entries: dict[str, ConnectorPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorPolicy]:
        return self.inner.list()


def new_cached_connector_policy_store(
    inner: MemoryConnectorPolicyStore,
    ttl: int,
    clock: Clock,
) -> ConnectorPolicyStore:
    return CachedConnectorPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorPolicyQuery:
    """Selects connector policies. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorPolicy]) -> list[ConnectorPolicy]:
        matched: list[ConnectorPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_policies(store: ConnectorPolicyStore, query: ConnectorPolicyQuery) -> list[ConnectorPolicy]:
    return query.apply(store.list())


@dataclass
class ConnectorPolicyView:
    """How screens and exports show a connector policy."""

    code: str
    title: str
    batch_size_text: str
    rate: str
    ceiling: str
    status_label: str


def to_connector_policy_view(item: ConnectorPolicy) -> ConnectorPolicyView:
    return ConnectorPolicyView(
        code=item.code,
        title=truncate(item.title, 40),
        batch_size_text=str(item.batch_size),
        rate=format(item.rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_connector_policy_views(items: list[ConnectorPolicy]) -> list[ConnectorPolicyView]:
    views: list[ConnectorPolicyView] = []
    for item in items:
        views.append(to_connector_policy_view(item))
    return views


def sum_connector_policy_view(view: ConnectorPolicyView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_rate = float(view.rate)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_batch_size) + parsed_rate + parsed_ceiling


def merge_connector_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def connector_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_connector_policy_code(code: str) -> str:
    """Puts a connector policy code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
