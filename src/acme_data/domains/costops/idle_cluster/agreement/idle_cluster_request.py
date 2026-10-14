"""Idle cluster requests: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.batch.budget_group import budget_group_bucket
from acme_data.domains.costops.budget.batch.legacy_budget_entry import LegacyBudgetEntry
from acme_data.domains.costops.idle_cluster.batch.idle_cluster_batch import (
    IdleClusterBatch,
    idle_cluster_batch_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterRequestStatus(StrEnum):
    """Where a idle cluster request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IdleClusterRequest:
    """The record of a idle cluster request and its current status."""

    code: str
    name: str
    budget: float
    minimum: float
    locale: str
    threshold: float
    contact_email: str
    unit: str
    status: IdleClusterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterRequestStatus) -> bool:
        match self.status:
            case IdleClusterRequestStatus.IDLE:
                match next_:
                    case IdleClusterRequestStatus.READY | IdleClusterRequestStatus.DRAINING:
                        return True
                return False
            case IdleClusterRequestStatus.WARMING:
                match next_:
                    case IdleClusterRequestStatus.STOPPED:
                        return True
                return False
            case IdleClusterRequestStatus.READY:
                return next_ == IdleClusterRequestStatus.DRAINING or next_ == IdleClusterRequestStatus.STOPPED
            case IdleClusterRequestStatus.DRAINING:
                match next_:
                    case IdleClusterRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'idle cluster request'} {self.code}"

    def net_load(self) -> float:
        return round(self.minimum + self.budget, 2)

    def copy(self) -> IdleClusterRequest:
        return IdleClusterRequest(
            code=self.code,
            name=self.name,
            budget=self.budget,
            minimum=self.minimum,
            locale=self.locale,
            threshold=self.threshold,
            contact_email=self.contact_email,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_idle_cluster_request(code: str, name: str) -> IdleClusterRequest:
    """Starts a idle cluster request in status idle."""
    return IdleClusterRequest(
        code=code,
        name=name,
        budget=0.0,
        minimum=0.0,
        locale="",
        threshold=0.0,
        contact_email="",
        unit="",
        status=IdleClusterRequestStatus.IDLE,
    )


class IdleClusterRequestRule(Protocol):
    """A rule a idle cluster request must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterRequest) -> list[str]: ...


@dataclass
class IdleClusterRequestCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRequestRequiredLocaleRule:
    message: str

    def check(self, item: IdleClusterRequest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IdleClusterRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class IdleClusterRequestLocaleLengthRule:
    max_length: int

    def check(self, item: IdleClusterRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRequestValidator:
    """Runs every rule of a idle cluster request."""

    rules: list[IdleClusterRequestRule]

    def validate(self, item: IdleClusterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_request_validator() -> IdleClusterRequestValidator:
    return IdleClusterRequestValidator(
        rules=[IdleClusterRequestCodeLengthRule(max_length=1000), IdleClusterRequestRequiredLocaleRule(message="idle cluster request needs an entry"), IdleClusterRequestAllowedCodeRule(allowed=["rolling", "weighted", "regional"]), IdleClusterRequestLocaleLengthRule(max_length=255)],
    )


class IdleClusterRequestStore(Protocol):
    """Keeps idle cluster requests by code."""

    def find(self, code: str) -> IdleClusterRequest | None: ...

    def save(self, item: IdleClusterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterRequest]: ...


@dataclass
class MemoryIdleClusterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterRequest]
    order: list[str]

    def find(self, code: str) -> IdleClusterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterRequest) -> None:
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

    def list(self) -> list[IdleClusterRequest]:
        out: list[IdleClusterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_request_store() -> IdleClusterRequestStore:
    return MemoryIdleClusterRequestStore(items={}, order=[])


@dataclass
class CachedIdleClusterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterRequestStore
    entries: dict[str, IdleClusterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterRequest]:
        return self.inner.list()


def new_cached_idle_cluster_request_store(
    inner: MemoryIdleClusterRequestStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterRequestStore:
    return CachedIdleClusterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterRequestQuery:
    """Selects idle cluster requests. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterRequest]) -> list[IdleClusterRequest]:
        matched: list[IdleClusterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_requests(
    store: IdleClusterRequestStore,
    query: IdleClusterRequestQuery,
) -> list[IdleClusterRequest]:
    return query.apply(store.list())


@dataclass
class IdleClusterRequestView:
    """How screens and exports show a idle cluster request."""

    code_text: str
    name: str
    budget: str
    minimum: str
    locale: str
    threshold: str
    contact_email: str
    unit: str
    status_label: str


def to_idle_cluster_request_view(item: IdleClusterRequest) -> IdleClusterRequestView:
    return IdleClusterRequestView(
        code_text=item.code,
        name=truncate(item.name, 64),
        budget=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        locale=item.locale,
        threshold=format(item.threshold, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_request_views(items: list[IdleClusterRequest]) -> list[IdleClusterRequestView]:
    views: list[IdleClusterRequestView] = []
    for item in items:
        views.append(to_idle_cluster_request_view(item))
    return views


def sum_idle_cluster_request_view(view: IdleClusterRequestView) -> float:
    parsed_budget = float(view.budget)
    parsed_minimum = float(view.minimum)
    parsed_threshold = float(view.threshold)
    return parsed_budget + parsed_minimum + parsed_threshold


@dataclass
class IdleClusterRequestReport:
    """Totals of idle cluster requests by locale."""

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


def build_idle_cluster_request_report(
    title: str,
    items: list[IdleClusterRequest],
    clock: Clock,
) -> IdleClusterRequestReport:
    groups: dict[str, list[IdleClusterRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return IdleClusterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterRequestCoordinator:
    """Moves idle cluster requests through their life cycle and keeps a journal of what it did."""

    store: IdleClusterRequestStore
    validator: IdleClusterRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster request {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_idle_cluster_request_coordinator(
    store: IdleClusterRequestStore,
    clock: Clock,
) -> IdleClusterRequestCoordinator:
    return IdleClusterRequestCoordinator(
        store=store,
        validator=default_idle_cluster_request_validator(),
        clock=clock,
        journal=[],
    )


def classify_idle_cluster_request(score: float) -> str:
    """Names the band a idle cluster request score falls in."""
    if score < 26.1:
        return "medium"
    if score < 56.1:
        return "minimal"
    return "critical"


def idle_cluster_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def idle_cluster_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_batches_for_request(items: list[IdleClusterBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_idle_cluster_requests_from_batch(items: list[IdleClusterBatch]) -> list[IdleClusterRequest]:
    out: list[IdleClusterRequest] = []
    for item in items:
        derived = new_idle_cluster_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_idle_cluster_request(item: IdleClusterRequest) -> float:
    return idle_cluster_batch_weight(7, True)


def summarize_legacy_budget_entries_for_request(items: list[LegacyBudgetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_idle_cluster_requests_from_entry(items: list[LegacyBudgetEntry]) -> list[IdleClusterRequest]:
    out: list[IdleClusterRequest] = []
    for item in items:
        derived = new_idle_cluster_request(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_idle_cluster_request(item: IdleClusterRequest) -> str:
    return budget_group_bucket(item.net_load())
