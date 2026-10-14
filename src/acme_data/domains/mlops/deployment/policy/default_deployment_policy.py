"""Default deployment policies: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDeploymentPolicyStatus(StrEnum):
    """Where a default deployment policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultDeploymentPolicy:
    """One default deployment policy, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    drift: float
    updated_at: int
    duration_minutes: int
    discount: float
    locale: str
    partition: str
    label: str
    status: DefaultDeploymentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeploymentPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeploymentPolicyStatus) -> bool:
        match self.status:
            case DefaultDeploymentPolicyStatus.REQUESTED:
                return next_ == DefaultDeploymentPolicyStatus.EXPIRED
            case DefaultDeploymentPolicyStatus.GRANTED:
                match next_:
                    case DefaultDeploymentPolicyStatus.REVOKED:
                        return True
                return False
            case DefaultDeploymentPolicyStatus.REVOKED:
                return next_ == DefaultDeploymentPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultDeploymentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default deployment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.drift - float(self.updated_at), 2)

    def copy(self) -> DefaultDeploymentPolicy:
        return DefaultDeploymentPolicy(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            drift=self.drift,
            updated_at=self.updated_at,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            locale=self.locale,
            partition=self.partition,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_deployment_policy(code: str, name: str) -> DefaultDeploymentPolicy:
    """Starts a default deployment policy in status requested."""
    return DefaultDeploymentPolicy(
        code=code,
        name=name,
        timezone="",
        drift=0.0,
        updated_at=0,
        duration_minutes=0,
        discount=0.0,
        locale="",
        partition="",
        label="",
        status=DefaultDeploymentPolicyStatus.REQUESTED,
    )


class DefaultDeploymentPolicyRule(Protocol):
    """A rule a default deployment policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeploymentPolicy) -> list[str]: ...


@dataclass
class DefaultDeploymentPolicyDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDeploymentPolicyRequiredTimezoneRule:
    message: str

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentPolicyLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentPolicyRequiredCodeRule:
    message: str

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentPolicyNameLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentPolicyDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeploymentPolicy) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDeploymentPolicyValidator:
    """Runs every rule of a default deployment policy."""

    rules: list[DefaultDeploymentPolicyRule]

    def validate(self, item: DefaultDeploymentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDeploymentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeploymentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_deployment_policy_validator() -> DefaultDeploymentPolicyValidator:
    return DefaultDeploymentPolicyValidator(
        rules=[DefaultDeploymentPolicyDiscountRangeRule(min=9.0, max=789.3), DefaultDeploymentPolicyRequiredTimezoneRule(message="default deployment policy needs an entry"), DefaultDeploymentPolicyLocaleLengthRule(max_length=86400), DefaultDeploymentPolicyRequiredCodeRule(message="default deployment policy needs an entry"), DefaultDeploymentPolicyNameLengthRule(max_length=255), DefaultDeploymentPolicyDriftRangeRule(min=6.2, max=3257.3)],
    )


class DefaultDeploymentPolicyStore(Protocol):
    """Keeps default deployment policies by code."""

    def find(self, code: str) -> DefaultDeploymentPolicy | None: ...

    def save(self, item: DefaultDeploymentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDeploymentPolicy]: ...


@dataclass
class MemoryDefaultDeploymentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDeploymentPolicy]
    order: list[str]

    def find(self, code: str) -> DefaultDeploymentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDeploymentPolicy) -> None:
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

    def list(self) -> list[DefaultDeploymentPolicy]:
        out: list[DefaultDeploymentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_deployment_policy_store() -> DefaultDeploymentPolicyStore:
    return MemoryDefaultDeploymentPolicyStore(items={}, order=[])


@dataclass
class CachedDefaultDeploymentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDeploymentPolicyStore
    entries: dict[str, DefaultDeploymentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDeploymentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDeploymentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDeploymentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDeploymentPolicy]:
        return self.inner.list()


def new_cached_default_deployment_policy_store(
    inner: MemoryDefaultDeploymentPolicyStore,
    ttl: int,
    clock: Clock,
) -> DefaultDeploymentPolicyStore:
    return CachedDefaultDeploymentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDeploymentPolicyQuery:
    """Selects default deployment policies. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDeploymentPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDeploymentPolicy]) -> list[DefaultDeploymentPolicy]:
        matched: list[DefaultDeploymentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_deployment_policies(
    store: DefaultDeploymentPolicyStore,
    query: DefaultDeploymentPolicyQuery,
) -> list[DefaultDeploymentPolicy]:
    return query.apply(store.list())


@dataclass
class DefaultDeploymentPolicyReport:
    """Totals of default deployment policies by locale."""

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


def build_default_deployment_policy_report(
    title: str,
    items: list[DefaultDeploymentPolicy],
    clock: Clock,
) -> DefaultDeploymentPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDeploymentPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultDeploymentPolicyWorkflow:
    """Moves default deployment policies through their life cycle and keeps a journal of what it did."""

    store: DefaultDeploymentPolicyStore
    validator: DefaultDeploymentPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default deployment policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDeploymentPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default deployment policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDeploymentPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_deployment_policy_workflow(
    store: DefaultDeploymentPolicyStore,
    clock: Clock,
) -> DefaultDeploymentPolicyWorkflow:
    return DefaultDeploymentPolicyWorkflow(
        store=store,
        validator=default_default_deployment_policy_validator(),
        clock=clock,
        journal=[],
    )


def default_deployment_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def default_deployment_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
