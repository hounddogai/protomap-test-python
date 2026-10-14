"""Lenient guardrail variances: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientGuardrailVarianceStatus(StrEnum):
    """Where a lenient guardrail variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientGuardrailVariance:
    """A lenient guardrail variance as the guardrail team keeps it."""

    code: str
    title: str
    job_id: str
    name: str
    retries: int
    updated_at: int
    owner_team: str
    window_days: int
    freshness_hours: int
    bytes_scanned: int
    partition: str
    status: LenientGuardrailVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailVarianceStatus) -> bool:
        match self.status:
            case LenientGuardrailVarianceStatus.DRAFT:
                return next_ == LenientGuardrailVarianceStatus.PENDING or next_ == LenientGuardrailVarianceStatus.ACTIVE
            case LenientGuardrailVarianceStatus.PENDING:
                return next_ == LenientGuardrailVarianceStatus.SUSPENDED or next_ == LenientGuardrailVarianceStatus.CLOSED
            case LenientGuardrailVarianceStatus.ACTIVE:
                return next_ == LenientGuardrailVarianceStatus.SUSPENDED
            case LenientGuardrailVarianceStatus.SUSPENDED:
                return next_ == LenientGuardrailVarianceStatus.CLOSED
        return False

    def move_to(self, next_: LenientGuardrailVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.freshness_hours) * float(self.retries), 2)

    def copy(self) -> LenientGuardrailVariance:
        return LenientGuardrailVariance(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            name=self.name,
            retries=self.retries,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            window_days=self.window_days,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_guardrail_variance(code: str, title: str) -> LenientGuardrailVariance:
    """Starts a lenient guardrail variance in status draft."""
    return LenientGuardrailVariance(
        code=code,
        title=title,
        job_id="",
        name="",
        retries=0,
        updated_at=0,
        owner_team="",
        window_days=0,
        freshness_hours=0,
        bytes_scanned=0,
        partition="",
        status=LenientGuardrailVarianceStatus.DRAFT,
    )


class LenientGuardrailVarianceRule(Protocol):
    """A rule a lenient guardrail variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailVariance) -> list[str]: ...


@dataclass
class LenientGuardrailVarianceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientGuardrailVariance) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientGuardrailVarianceJobIdLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailVariance) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LenientGuardrailVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientGuardrailVarianceValidator:
    """Runs every rule of a lenient guardrail variance."""

    rules: list[LenientGuardrailVarianceRule]

    def validate(self, item: LenientGuardrailVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGuardrailVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_variance_validator() -> LenientGuardrailVarianceValidator:
    return LenientGuardrailVarianceValidator(
        rules=[LenientGuardrailVarianceUpdatedAtRangeRule(min=64, max=3600), LenientGuardrailVarianceJobIdLengthRule(max_length=64), LenientGuardrailVarianceCodePrefixRule(prefix="REF")],
    )


class LenientGuardrailVarianceStore(Protocol):
    """Keeps lenient guardrail variances by code."""

    def find(self, code: str) -> LenientGuardrailVariance | None: ...

    def save(self, item: LenientGuardrailVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailVariance]: ...


@dataclass
class MemoryLenientGuardrailVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailVariance]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailVariance) -> None:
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

    def list(self) -> list[LenientGuardrailVariance]:
        out: list[LenientGuardrailVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_variance_store() -> LenientGuardrailVarianceStore:
    return MemoryLenientGuardrailVarianceStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailVarianceStore
    entries: dict[str, LenientGuardrailVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailVariance]:
        return self.inner.list()


def new_cached_lenient_guardrail_variance_store(
    inner: MemoryLenientGuardrailVarianceStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailVarianceStore:
    return CachedLenientGuardrailVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailVarianceQuery:
    """Selects lenient guardrail variances. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailVariance]) -> list[LenientGuardrailVariance]:
        matched: list[LenientGuardrailVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_variances(
    store: LenientGuardrailVarianceStore,
    query: LenientGuardrailVarianceQuery,
) -> list[LenientGuardrailVariance]:
    return query.apply(store.list())


@dataclass
class LenientGuardrailVarianceView:
    """How screens and exports show a lenient guardrail variance."""

    code_text: str
    title_text: str
    job_id: str
    name: str
    retries: str
    updated_at: str
    owner_team_text: str
    window_days: str
    freshness_hours: str
    bytes_scanned: str
    partition: str
    status_label: str


def to_lenient_guardrail_variance_view(item: LenientGuardrailVariance) -> LenientGuardrailVarianceView:
    return LenientGuardrailVarianceView(
        code_text=item.code,
        title_text=item.title,
        job_id=item.job_id,
        name=truncate(item.name, 120),
        retries=str(item.retries),
        updated_at=str(item.updated_at),
        owner_team_text=truncate(item.owner_team, 80),
        window_days=str(item.window_days),
        freshness_hours=str(item.freshness_hours),
        bytes_scanned=str(item.bytes_scanned),
        partition=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_guardrail_variance_views(
    items: list[LenientGuardrailVariance],
) -> list[LenientGuardrailVarianceView]:
    views: list[LenientGuardrailVarianceView] = []
    for item in items:
        views.append(to_lenient_guardrail_variance_view(item))
    return views


def sum_lenient_guardrail_variance_view(view: LenientGuardrailVarianceView) -> float:
    parsed_retries = int(view.retries)
    parsed_updated_at = int(view.updated_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_retries) + float(parsed_updated_at) + float(parsed_window_days)


@dataclass
class LenientGuardrailVarianceWorkflow:
    """Moves lenient guardrail variances through their life cycle and keeps a journal of what it did."""

    store: LenientGuardrailVarianceStore
    validator: LenientGuardrailVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGuardrailVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGuardrailVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_lenient_guardrail_variance_workflow(
    store: LenientGuardrailVarianceStore,
    clock: Clock,
) -> LenientGuardrailVarianceWorkflow:
    return LenientGuardrailVarianceWorkflow(
        store=store,
        validator=default_lenient_guardrail_variance_validator(),
        clock=clock,
        journal=[],
    )


def lenient_guardrail_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44615.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44615.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_guardrail_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-guardrail-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_guardrail_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_guardrail_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
