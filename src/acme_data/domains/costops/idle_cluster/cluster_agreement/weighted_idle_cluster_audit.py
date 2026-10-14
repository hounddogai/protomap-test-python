"""Weighted idle cluster audits: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class WeightedIdleClusterAuditStatus(StrEnum):
    """Where a weighted idle cluster audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedIdleClusterAudit:
    """A weighted idle cluster audit as the idle cluster team keeps it."""

    code: str
    title: str
    currency: str
    rate: float
    country: str
    name: str
    source: str
    description: str
    phone: str
    ratio: float
    drift: float
    status: WeightedIdleClusterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIdleClusterAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedIdleClusterAuditStatus) -> bool:
        match self.status:
            case WeightedIdleClusterAuditStatus.PROPOSED:
                return next_ == WeightedIdleClusterAuditStatus.REJECTED
            case WeightedIdleClusterAuditStatus.APPROVED:
                match next_:
                    case WeightedIdleClusterAuditStatus.REJECTED:
                        return True
                return False
            case WeightedIdleClusterAuditStatus.REJECTED:
                match next_:
                    case WeightedIdleClusterAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIdleClusterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted idle cluster audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted idle cluster audit'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.drift + self.rate, 2)

    def copy(self) -> WeightedIdleClusterAudit:
        return WeightedIdleClusterAudit(
            code=self.code,
            title=self.title,
            currency=self.currency,
            rate=self.rate,
            country=self.country,
            name=self.name,
            source=self.source,
            description=self.description,
            phone=self.phone,
            ratio=self.ratio,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_idle_cluster_audit(code: str, title: str) -> WeightedIdleClusterAudit:
    """Starts a weighted idle cluster audit in status proposed."""
    return WeightedIdleClusterAudit(
        code=code,
        title=title,
        currency="",
        rate=0.0,
        country="",
        name="",
        source="",
        description="",
        phone="",
        ratio=0.0,
        drift=0.0,
        status=WeightedIdleClusterAuditStatus.PROPOSED,
    )


class WeightedIdleClusterAuditRule(Protocol):
    """A rule a weighted idle cluster audit must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIdleClusterAudit) -> list[str]: ...


@dataclass
class WeightedIdleClusterAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterAudit) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterAuditCodeLengthRule:
    max_length: int

    def check(self, item: WeightedIdleClusterAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIdleClusterAuditTitleLengthRule:
    max_length: int

    def check(self, item: WeightedIdleClusterAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIdleClusterAuditRatioRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterAudit) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterAuditValidator:
    """Runs every rule of a weighted idle cluster audit."""

    rules: list[WeightedIdleClusterAuditRule]

    def validate(self, item: WeightedIdleClusterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedIdleClusterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIdleClusterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_idle_cluster_audit_validator() -> WeightedIdleClusterAuditValidator:
    return WeightedIdleClusterAuditValidator(
        rules=[WeightedIdleClusterAuditRateRangeRule(min=7.9, max=466.5), WeightedIdleClusterAuditCodeLengthRule(max_length=32), WeightedIdleClusterAuditTitleLengthRule(max_length=3600), WeightedIdleClusterAuditRatioRangeRule(min=2.1, max=510.0)],
    )


class WeightedIdleClusterAuditStore(Protocol):
    """Keeps weighted idle cluster audits by code."""

    def find(self, code: str) -> WeightedIdleClusterAudit | None: ...

    def save(self, item: WeightedIdleClusterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIdleClusterAudit]: ...


@dataclass
class MemoryWeightedIdleClusterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIdleClusterAudit]
    order: list[str]

    def find(self, code: str) -> WeightedIdleClusterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIdleClusterAudit) -> None:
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

    def list(self) -> list[WeightedIdleClusterAudit]:
        out: list[WeightedIdleClusterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_idle_cluster_audit_store() -> WeightedIdleClusterAuditStore:
    return MemoryWeightedIdleClusterAuditStore(items={}, order=[])


@dataclass
class CachedWeightedIdleClusterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIdleClusterAuditStore
    entries: dict[str, WeightedIdleClusterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIdleClusterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIdleClusterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIdleClusterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIdleClusterAudit]:
        return self.inner.list()


def new_cached_weighted_idle_cluster_audit_store(
    inner: MemoryWeightedIdleClusterAuditStore,
    ttl: int,
    clock: Clock,
) -> WeightedIdleClusterAuditStore:
    return CachedWeightedIdleClusterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIdleClusterAuditQuery:
    """Selects weighted idle cluster audits. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIdleClusterAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIdleClusterAudit]) -> list[WeightedIdleClusterAudit]:
        matched: list[WeightedIdleClusterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_idle_cluster_audits(
    store: WeightedIdleClusterAuditStore,
    query: WeightedIdleClusterAuditQuery,
) -> list[WeightedIdleClusterAudit]:
    return query.apply(store.list())


@dataclass
class WeightedIdleClusterAuditView:
    """How screens and exports show a weighted idle cluster audit."""

    code_text: str
    title_text: str
    currency: str
    rate_text: str
    country: str
    name: str
    source: str
    description: str
    phone: str
    ratio: str
    drift: str
    status_label: str


def to_weighted_idle_cluster_audit_view(item: WeightedIdleClusterAudit) -> WeightedIdleClusterAuditView:
    return WeightedIdleClusterAuditView(
        code_text=item.code,
        title_text=item.title,
        currency=truncate(item.currency, 120),
        rate_text=format(item.rate, ".2f"),
        country=item.country,
        name=item.name,
        source=truncate(item.source, 80),
        description=item.description,
        phone=item.phone,
        ratio=format(item.ratio, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_idle_cluster_audit_views(
    items: list[WeightedIdleClusterAudit],
) -> list[WeightedIdleClusterAuditView]:
    views: list[WeightedIdleClusterAuditView] = []
    for item in items:
        views.append(to_weighted_idle_cluster_audit_view(item))
    return views


def sum_weighted_idle_cluster_audit_view(view: WeightedIdleClusterAuditView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_ratio = float(view.ratio)
    parsed_drift = float(view.drift)
    return parsed_rate + parsed_ratio + parsed_drift


@dataclass
class WeightedIdleClusterAuditDesk:
    """Moves weighted idle cluster audits through their life cycle and keeps a journal of what it did."""

    store: WeightedIdleClusterAuditStore
    validator: WeightedIdleClusterAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIdleClusterAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIdleClusterAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_weighted_idle_cluster_audit_desk(
    store: WeightedIdleClusterAuditStore,
    clock: Clock,
) -> WeightedIdleClusterAuditDesk:
    return WeightedIdleClusterAuditDesk(
        store=store,
        validator=default_weighted_idle_cluster_audit_validator(),
        clock=clock,
        journal=[],
    )


def weighted_idle_cluster_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def weighted_idle_cluster_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96340.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96340.0:
            break
        spent += amount
        accepted += 1
    return accepted
