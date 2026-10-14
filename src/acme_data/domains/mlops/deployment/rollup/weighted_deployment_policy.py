"""Weighted deployment policies: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedDeploymentPolicyStatus(StrEnum):
    """Where a weighted deployment policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedDeploymentPolicy:
    """The record of a weighted deployment policy and its current status."""

    code: str
    label: str
    dataset_id: str
    pinned: bool
    archived: bool
    batch_size: int
    cost: float
    revision: int
    title: str
    ends_at: int
    amount: float
    status: WeightedDeploymentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentPolicyStatus) -> bool:
        match self.status:
            case WeightedDeploymentPolicyStatus.DRAFT:
                return next_ == WeightedDeploymentPolicyStatus.PENDING
            case WeightedDeploymentPolicyStatus.PENDING:
                return next_ == WeightedDeploymentPolicyStatus.SUSPENDED
            case WeightedDeploymentPolicyStatus.ACTIVE:
                return next_ == WeightedDeploymentPolicyStatus.SUSPENDED
            case WeightedDeploymentPolicyStatus.SUSPENDED:
                return next_ == WeightedDeploymentPolicyStatus.CLOSED
        return False

    def move_to(self, next_: WeightedDeploymentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.revision) - float(self.batch_size), 2)

    def copy(self) -> WeightedDeploymentPolicy:
        return WeightedDeploymentPolicy(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            pinned=self.pinned,
            archived=self.archived,
            batch_size=self.batch_size,
            cost=self.cost,
            revision=self.revision,
            title=self.title,
            ends_at=self.ends_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_deployment_policy(code: str, label: str) -> WeightedDeploymentPolicy:
    """Starts a weighted deployment policy in status draft."""
    return WeightedDeploymentPolicy(
        code=code,
        label=label,
        dataset_id="",
        pinned=False,
        archived=False,
        batch_size=0,
        cost=0.0,
        revision=0,
        title="",
        ends_at=0,
        amount=0.0,
        status=WeightedDeploymentPolicyStatus.DRAFT,
    )


class WeightedDeploymentPolicyRule(Protocol):
    """A rule a weighted deployment policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeploymentPolicy) -> list[str]: ...


@dataclass
class WeightedDeploymentPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedDeploymentPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class WeightedDeploymentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: WeightedDeploymentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeploymentPolicyRequiredDatasetIdRule:
    message: str

    def check(self, item: WeightedDeploymentPolicy) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeploymentPolicyTitleLengthRule:
    max_length: int

    def check(self, item: WeightedDeploymentPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeploymentPolicyCostRangeRule:
    min: float
    max: float

    def check(self, item: WeightedDeploymentPolicy) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class WeightedDeploymentPolicyValidator:
    """Runs every rule of a weighted deployment policy."""

    rules: list[WeightedDeploymentPolicyRule]

    def validate(self, item: WeightedDeploymentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDeploymentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeploymentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_deployment_policy_validator() -> WeightedDeploymentPolicyValidator:
    return WeightedDeploymentPolicyValidator(
        rules=[WeightedDeploymentPolicyAllowedCodeRule(allowed=["lenient"]), WeightedDeploymentPolicyCodeLengthRule(max_length=255), WeightedDeploymentPolicyRequiredDatasetIdRule(message="weighted deployment policy needs an entry"), WeightedDeploymentPolicyTitleLengthRule(max_length=86400), WeightedDeploymentPolicyCostRangeRule(min=8.6, max=4432.3)],
    )


class WeightedDeploymentPolicyStore(Protocol):
    """Keeps weighted deployment policies by code."""

    def find(self, code: str) -> WeightedDeploymentPolicy | None: ...

    def save(self, item: WeightedDeploymentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentPolicy]: ...


@dataclass
class MemoryWeightedDeploymentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentPolicy]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentPolicy) -> None:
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

    def list(self) -> list[WeightedDeploymentPolicy]:
        out: list[WeightedDeploymentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_policy_store() -> WeightedDeploymentPolicyStore:
    return MemoryWeightedDeploymentPolicyStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentPolicyStore
    entries: dict[str, WeightedDeploymentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentPolicy]:
        return self.inner.list()


def new_cached_weighted_deployment_policy_store(
    inner: MemoryWeightedDeploymentPolicyStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentPolicyStore:
    return CachedWeightedDeploymentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentPolicyQuery:
    """Selects weighted deployment policies. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentPolicy]) -> list[WeightedDeploymentPolicy]:
        matched: list[WeightedDeploymentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_policies(
    store: WeightedDeploymentPolicyStore,
    query: WeightedDeploymentPolicyQuery,
) -> list[WeightedDeploymentPolicy]:
    return query.apply(store.list())


@dataclass
class WeightedDeploymentPolicyView:
    """How screens and exports show a weighted deployment policy."""

    code: str
    label: str
    dataset_id: str
    pinned: str
    archived: str
    batch_size_text: str
    cost: str
    revision: str
    title: str
    ends_at_text: str
    amount: str
    status_label: str


def to_weighted_deployment_policy_view(item: WeightedDeploymentPolicy) -> WeightedDeploymentPolicyView:
    return WeightedDeploymentPolicyView(
        code=item.code,
        label=truncate(item.label, 40),
        dataset_id=item.dataset_id,
        pinned=f"{item.pinned}",
        archived=f"{item.archived}",
        batch_size_text=str(item.batch_size),
        cost=format(item.cost, ".2f"),
        revision=str(item.revision),
        title=item.title,
        ends_at_text=str(item.ends_at),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_deployment_policy_views(
    items: list[WeightedDeploymentPolicy],
) -> list[WeightedDeploymentPolicyView]:
    views: list[WeightedDeploymentPolicyView] = []
    for item in items:
        views.append(to_weighted_deployment_policy_view(item))
    return views


def sum_weighted_deployment_policy_view(view: WeightedDeploymentPolicyView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_cost = float(view.cost)
    parsed_revision = int(view.revision)
    return float(parsed_batch_size) + parsed_cost + float(parsed_revision)


@dataclass
class WeightedDeploymentPolicyReport:
    """Totals of weighted deployment policies by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_deployment_policy_report(
    title: str,
    items: list[WeightedDeploymentPolicy],
    clock: Clock,
) -> WeightedDeploymentPolicyReport:
    groups: dict[str, list[WeightedDeploymentPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedDeploymentPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return WeightedDeploymentPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedDeploymentPolicyWorkflow:
    """Moves weighted deployment policies through their life cycle and keeps a journal of what it did."""

    store: WeightedDeploymentPolicyStore
    validator: WeightedDeploymentPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted deployment policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedDeploymentPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted deployment policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedDeploymentPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_deployment_policy_workflow(
    store: WeightedDeploymentPolicyStore,
    clock: Clock,
) -> WeightedDeploymentPolicyWorkflow:
    return WeightedDeploymentPolicyWorkflow(
        store=store,
        validator=default_weighted_deployment_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_weighted_deployment_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-deployment-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_deployment_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_weighted_deployment_policy_code(code: str) -> str:
    """Puts a weighted deployment policy code in its canonical WDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDP-"):
        return clean
    return f"WDP-{clean.replace(' ', '-')}"
