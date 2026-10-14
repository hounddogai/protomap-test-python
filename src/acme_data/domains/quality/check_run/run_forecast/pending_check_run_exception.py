"""Pending check run exceptions: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.exception.seasonal_incident_exception import (
    SeasonalIncidentException,
    seasonal_incident_exception_bucket,
)
from acme_data.domains.quality.rule_set.claim.capped_rule_set_summary import (
    CappedRuleSetSummary,
    capped_rule_set_summary_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingCheckRunExceptionStatus(StrEnum):
    """Where a pending check run exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingCheckRunException:
    """The record of a pending check run exception and its current status."""

    code: str
    name: str
    channel: str
    null_ratio: float
    tags: list[str]
    summary: str
    margin: float
    locale: str
    attempts: int
    created_at: int
    status: PendingCheckRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunExceptionStatus) -> bool:
        match self.status:
            case PendingCheckRunExceptionStatus.CREATED:
                return next_ == PendingCheckRunExceptionStatus.VALIDATED or next_ == PendingCheckRunExceptionStatus.RETIRED
            case PendingCheckRunExceptionStatus.VALIDATED:
                match next_:
                    case PendingCheckRunExceptionStatus.PUBLISHED:
                        return True
                return False
            case PendingCheckRunExceptionStatus.PUBLISHED:
                return next_ == PendingCheckRunExceptionStatus.RETIRED
        return False

    def move_to(self, next_: PendingCheckRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.margin - self.null_ratio, 2)

    def copy(self) -> PendingCheckRunException:
        return PendingCheckRunException(
            code=self.code,
            name=self.name,
            channel=self.channel,
            null_ratio=self.null_ratio,
            tags=self.tags,
            summary=self.summary,
            margin=self.margin,
            locale=self.locale,
            attempts=self.attempts,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_check_run_exception(code: str, name: str) -> PendingCheckRunException:
    """Starts a pending check run exception in status created."""
    return PendingCheckRunException(
        code=code,
        name=name,
        channel="",
        null_ratio=0.0,
        tags=[],
        summary="",
        margin=0.0,
        locale="",
        attempts=0,
        created_at=0,
        status=PendingCheckRunExceptionStatus.CREATED,
    )


class PendingCheckRunExceptionRule(Protocol):
    """A rule a pending check run exception must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunException) -> list[str]: ...


@dataclass
class PendingCheckRunExceptionRequiredSummaryRule:
    message: str

    def check(self, item: PendingCheckRunException) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunExceptionTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingCheckRunException) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingCheckRunExceptionRequiredChannelRule:
    message: str

    def check(self, item: PendingCheckRunException) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunExceptionAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunException) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class PendingCheckRunExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunExceptionRequiredCodeRule:
    message: str

    def check(self, item: PendingCheckRunException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunExceptionValidator:
    """Runs every rule of a pending check run exception."""

    rules: list[PendingCheckRunExceptionRule]

    def validate(self, item: PendingCheckRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCheckRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_exception_validator() -> PendingCheckRunExceptionValidator:
    return PendingCheckRunExceptionValidator(
        rules=[PendingCheckRunExceptionRequiredSummaryRule(message="pending check run exception needs this field"), PendingCheckRunExceptionTagsLimitRule(max_count=255, banned=["manual"]), PendingCheckRunExceptionRequiredChannelRule(message="pending check run exception needs an entry"), PendingCheckRunExceptionAttemptsRangeRule(min=32, max=255), PendingCheckRunExceptionSummaryLengthRule(max_length=80), PendingCheckRunExceptionRequiredCodeRule(message="pending check run exception needs an entry")],
    )


class PendingCheckRunExceptionStore(Protocol):
    """Keeps pending check run exceptions by code."""

    def find(self, code: str) -> PendingCheckRunException | None: ...

    def save(self, item: PendingCheckRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunException]: ...


@dataclass
class MemoryPendingCheckRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunException]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunException) -> None:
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

    def list(self) -> list[PendingCheckRunException]:
        out: list[PendingCheckRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_exception_store() -> PendingCheckRunExceptionStore:
    return MemoryPendingCheckRunExceptionStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunExceptionStore
    entries: dict[str, PendingCheckRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunException]:
        return self.inner.list()


def new_cached_pending_check_run_exception_store(
    inner: MemoryPendingCheckRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunExceptionStore:
    return CachedPendingCheckRunExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunExceptionQuery:
    """Selects pending check run exceptions. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunException]) -> list[PendingCheckRunException]:
        matched: list[PendingCheckRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_exceptions(
    store: PendingCheckRunExceptionStore,
    query: PendingCheckRunExceptionQuery,
) -> list[PendingCheckRunException]:
    return query.apply(store.list())


@dataclass
class PendingCheckRunExceptionWorkflow:
    """Moves pending check run exceptions through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunExceptionStore
    validator: PendingCheckRunExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_check_run_exception_workflow(
    store: PendingCheckRunExceptionStore,
    clock: Clock,
) -> PendingCheckRunExceptionWorkflow:
    return PendingCheckRunExceptionWorkflow(
        store=store,
        validator=default_pending_check_run_exception_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_check_run_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-check-run-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_check_run_exception_code(code: str) -> str:
    """Puts a pending check run exception code in its canonical PCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCRE-"):
        return clean
    return f"PCRE-{clean.replace(' ', '-')}"


def pending_check_run_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82492.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82492.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_incident_exceptions_for_exception(
    items: list[SeasonalIncidentException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_pending_check_run_exceptions_from_exception(
    items: list[SeasonalIncidentException],
) -> list[PendingCheckRunException]:
    out: list[PendingCheckRunException] = []
    for item in items:
        derived = new_pending_check_run_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_pending_check_run_exception(item: PendingCheckRunException) -> str:
    return seasonal_incident_exception_bucket(item.net_value())


def summarize_capped_rule_set_summaries_for_exception(items: list[CappedRuleSetSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_check_run_exceptions_from_summary(
    items: list[CappedRuleSetSummary],
) -> list[PendingCheckRunException]:
    out: list[PendingCheckRunException] = []
    for item in items:
        derived = new_pending_check_run_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_pending_check_run_exception(item: PendingCheckRunException) -> float:
    return capped_rule_set_summary_weight(5, True)
