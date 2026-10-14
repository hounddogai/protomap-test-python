"""Default dead letter audits: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.allocation.adaptive_replay_allocation import AdaptiveReplayAllocation
from acme_data.domains.streaming.replay.allocation.manual_replay_allocation import classify_manual_replay_allocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultDeadLetterAuditStatus(StrEnum):
    """Where a default dead letter audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultDeadLetterAudit:
    """The record of a default dead letter audit and its current status."""

    code: str
    label: str
    locale: str
    phone: str
    currency: str
    contact_email: str
    ceiling: float
    summary: str
    weight: float
    null_ratio: float
    status: DefaultDeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterAuditStatus) -> bool:
        match self.status:
            case DefaultDeadLetterAuditStatus.IDLE:
                match next_:
                    case DefaultDeadLetterAuditStatus.STOPPED:
                        return True
                return False
            case DefaultDeadLetterAuditStatus.WARMING:
                return next_ == DefaultDeadLetterAuditStatus.READY or next_ == DefaultDeadLetterAuditStatus.STOPPED
            case DefaultDeadLetterAuditStatus.READY:
                match next_:
                    case DefaultDeadLetterAuditStatus.STOPPED:
                        return True
                return False
            case DefaultDeadLetterAuditStatus.DRAINING:
                return next_ == DefaultDeadLetterAuditStatus.STOPPED
        return False

    def move_to(self, next_: DefaultDeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.null_ratio + self.ceiling, 2)

    def copy(self) -> DefaultDeadLetterAudit:
        return DefaultDeadLetterAudit(
            code=self.code,
            label=self.label,
            locale=self.locale,
            phone=self.phone,
            currency=self.currency,
            contact_email=self.contact_email,
            ceiling=self.ceiling,
            summary=self.summary,
            weight=self.weight,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_dead_letter_audit(code: str, label: str) -> DefaultDeadLetterAudit:
    """Starts a default dead letter audit in status idle."""
    return DefaultDeadLetterAudit(
        code=code,
        label=label,
        locale="",
        phone="",
        currency="",
        contact_email="",
        ceiling=0.0,
        summary="",
        weight=0.0,
        null_ratio=0.0,
        status=DefaultDeadLetterAuditStatus.IDLE,
    )


class DefaultDeadLetterAuditRule(Protocol):
    """A rule a default dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterAudit) -> list[str]: ...


@dataclass
class DefaultDeadLetterAuditCodePrefixRule:
    prefix: str

    def check(self, item: DefaultDeadLetterAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultDeadLetterAuditNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeadLetterAudit) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDeadLetterAuditCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterAuditLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterAudit) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterAuditValidator:
    """Runs every rule of a default dead letter audit."""

    rules: list[DefaultDeadLetterAuditRule]

    def validate(self, item: DefaultDeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_audit_validator() -> DefaultDeadLetterAuditValidator:
    return DefaultDeadLetterAuditValidator(
        rules=[DefaultDeadLetterAuditCodePrefixRule(prefix="REF"), DefaultDeadLetterAuditNullRatioRangeRule(min=8.8, max=765.8), DefaultDeadLetterAuditCodeLengthRule(max_length=120), DefaultDeadLetterAuditLocaleLengthRule(max_length=64)],
    )


class DefaultDeadLetterAuditStore(Protocol):
    """Keeps default dead letter audits by code."""

    def find(self, code: str) -> DefaultDeadLetterAudit | None: ...

    def save(self, item: DefaultDeadLetterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDeadLetterAudit]: ...


@dataclass
class MemoryDefaultDeadLetterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDeadLetterAudit]
    order: list[str]

    def find(self, code: str) -> DefaultDeadLetterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDeadLetterAudit) -> None:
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

    def list(self) -> list[DefaultDeadLetterAudit]:
        out: list[DefaultDeadLetterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dead_letter_audit_store() -> DefaultDeadLetterAuditStore:
    return MemoryDefaultDeadLetterAuditStore(items={}, order=[])


@dataclass
class CachedDefaultDeadLetterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDeadLetterAuditStore
    entries: dict[str, DefaultDeadLetterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDeadLetterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDeadLetterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDeadLetterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDeadLetterAudit]:
        return self.inner.list()


def new_cached_default_dead_letter_audit_store(
    inner: MemoryDefaultDeadLetterAuditStore,
    ttl: int,
    clock: Clock,
) -> DefaultDeadLetterAuditStore:
    return CachedDefaultDeadLetterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDeadLetterAuditQuery:
    """Selects default dead letter audits. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDeadLetterAudit) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDeadLetterAudit]) -> list[DefaultDeadLetterAudit]:
        matched: list[DefaultDeadLetterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dead_letter_audits(
    store: DefaultDeadLetterAuditStore,
    query: DefaultDeadLetterAuditQuery,
) -> list[DefaultDeadLetterAudit]:
    return query.apply(store.list())


@dataclass
class DefaultDeadLetterAuditManager:
    """Moves default dead letter audits through their life cycle and keeps a journal of what it did."""

    store: DefaultDeadLetterAuditStore
    validator: DefaultDeadLetterAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dead letter audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDeadLetterAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default dead letter audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDeadLetterAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_default_dead_letter_audit_manager(
    store: DefaultDeadLetterAuditStore,
    clock: Clock,
) -> DefaultDeadLetterAuditManager:
    return DefaultDeadLetterAuditManager(
        store=store,
        validator=default_default_dead_letter_audit_validator(),
        clock=clock,
        journal=[],
    )


def classify_default_dead_letter_audit(score: float) -> str:
    """Names the band a default dead letter audit score falls in."""
    if score < 17.9:
        return "ok"
    if score < 63.1:
        return "minimal"
    if score < 80.6:
        return "watch"
    return "medium"


def probe_default_dead_letter_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-dead-letter-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def default_dead_letter_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def default_dead_letter_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68864.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68864.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_replay_allocations_for_audit(items: list[AdaptiveReplayAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_default_dead_letter_audits_from_allocation(
    items: list[AdaptiveReplayAllocation],
) -> list[DefaultDeadLetterAudit]:
    out: list[DefaultDeadLetterAudit] = []
    for item in items:
        derived = new_default_dead_letter_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_default_dead_letter_audit(item: DefaultDeadLetterAudit) -> str:
    return classify_manual_replay_allocation(item.projected_exposure())
