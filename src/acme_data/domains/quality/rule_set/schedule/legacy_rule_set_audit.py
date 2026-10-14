"""Legacy rule set audits: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyRuleSetAuditStatus(StrEnum):
    """Where a legacy rule set audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyRuleSetAudit:
    """A legacy rule set audit as the rule set team keeps it."""

    code: str
    label: str
    ratio: float
    ends_at: int
    limit: int
    pinned: bool
    rate: float
    version: int
    freshness_hours: int
    status: LegacyRuleSetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRuleSetAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyRuleSetAuditStatus) -> bool:
        match self.status:
            case LegacyRuleSetAuditStatus.DRAFT:
                return next_ == LegacyRuleSetAuditStatus.ACTIVE or next_ == LegacyRuleSetAuditStatus.SUSPENDED
            case LegacyRuleSetAuditStatus.PENDING:
                match next_:
                    case LegacyRuleSetAuditStatus.ACTIVE | LegacyRuleSetAuditStatus.SUSPENDED:
                        return True
                return False
            case LegacyRuleSetAuditStatus.ACTIVE:
                return next_ == LegacyRuleSetAuditStatus.SUSPENDED
            case LegacyRuleSetAuditStatus.SUSPENDED:
                match next_:
                    case LegacyRuleSetAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRuleSetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rule set audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) - self.ratio, 2)

    def copy(self) -> LegacyRuleSetAudit:
        return LegacyRuleSetAudit(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            ends_at=self.ends_at,
            limit=self.limit,
            pinned=self.pinned,
            rate=self.rate,
            version=self.version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_rule_set_audit(code: str, label: str) -> LegacyRuleSetAudit:
    """Starts a legacy rule set audit in status draft."""
    return LegacyRuleSetAudit(
        code=code,
        label=label,
        ratio=0.0,
        ends_at=0,
        limit=0,
        pinned=False,
        rate=0.0,
        version=0,
        freshness_hours=0,
        status=LegacyRuleSetAuditStatus.DRAFT,
    )


class LegacyRuleSetAuditRule(Protocol):
    """A rule a legacy rule set audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRuleSetAudit) -> list[str]: ...


@dataclass
class LegacyRuleSetAuditLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRuleSetAudit) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LegacyRuleSetAuditRequiredLabelRule:
    message: str

    def check(self, item: LegacyRuleSetAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRuleSetAuditLabelLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetAuditValidator:
    """Runs every rule of a legacy rule set audit."""

    rules: list[LegacyRuleSetAuditRule]

    def validate(self, item: LegacyRuleSetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyRuleSetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRuleSetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rule_set_audit_validator() -> LegacyRuleSetAuditValidator:
    return LegacyRuleSetAuditValidator(
        rules=[LegacyRuleSetAuditLimitRangeRule(min=16, max=64), LegacyRuleSetAuditRequiredLabelRule(message="legacy rule set audit needs an entry"), LegacyRuleSetAuditLabelLengthRule(max_length=32)],
    )


class LegacyRuleSetAuditStore(Protocol):
    """Keeps legacy rule set audits by code."""

    def find(self, code: str) -> LegacyRuleSetAudit | None: ...

    def save(self, item: LegacyRuleSetAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRuleSetAudit]: ...


@dataclass
class MemoryLegacyRuleSetAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRuleSetAudit]
    order: list[str]

    def find(self, code: str) -> LegacyRuleSetAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRuleSetAudit) -> None:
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

    def list(self) -> list[LegacyRuleSetAudit]:
        out: list[LegacyRuleSetAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rule_set_audit_store() -> LegacyRuleSetAuditStore:
    return MemoryLegacyRuleSetAuditStore(items={}, order=[])


@dataclass
class CachedLegacyRuleSetAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRuleSetAuditStore
    entries: dict[str, LegacyRuleSetAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRuleSetAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRuleSetAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRuleSetAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRuleSetAudit]:
        return self.inner.list()


def new_cached_legacy_rule_set_audit_store(
    inner: MemoryLegacyRuleSetAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyRuleSetAuditStore:
    return CachedLegacyRuleSetAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRuleSetAuditQuery:
    """Selects legacy rule set audits. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRuleSetAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRuleSetAudit]) -> list[LegacyRuleSetAudit]:
        matched: list[LegacyRuleSetAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rule_set_audits(
    store: LegacyRuleSetAuditStore,
    query: LegacyRuleSetAuditQuery,
) -> list[LegacyRuleSetAudit]:
    return query.apply(store.list())


@dataclass
class LegacyRuleSetAuditView:
    """How screens and exports show a legacy rule set audit."""

    code: str
    label_text: str
    ratio: str
    ends_at: str
    limit: str
    pinned: str
    rate_text: str
    version: str
    freshness_hours: str
    status_label: str


def to_legacy_rule_set_audit_view(item: LegacyRuleSetAudit) -> LegacyRuleSetAuditView:
    return LegacyRuleSetAuditView(
        code=item.code,
        label_text=truncate(item.label, 40),
        ratio=format(item.ratio, ".2f"),
        ends_at=str(item.ends_at),
        limit=str(item.limit),
        pinned=f"{item.pinned}",
        rate_text=format(item.rate, ".2f"),
        version=str(item.version),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_rule_set_audit_views(items: list[LegacyRuleSetAudit]) -> list[LegacyRuleSetAuditView]:
    views: list[LegacyRuleSetAuditView] = []
    for item in items:
        views.append(to_legacy_rule_set_audit_view(item))
    return views


def sum_legacy_rule_set_audit_view(view: LegacyRuleSetAuditView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at)
    parsed_limit = int(view.limit)
    return parsed_ratio + float(parsed_ends_at) + float(parsed_limit)


@dataclass
class LegacyRuleSetAuditDesk:
    """Moves legacy rule set audits through their life cycle and keeps a journal of what it did."""

    store: LegacyRuleSetAuditStore
    validator: LegacyRuleSetAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRuleSetAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRuleSetAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_rule_set_audit_desk(store: LegacyRuleSetAuditStore, clock: Clock) -> LegacyRuleSetAuditDesk:
    return LegacyRuleSetAuditDesk(
        store=store,
        validator=default_legacy_rule_set_audit_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_rule_set_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-rule-set-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_rule_set_audit(score: float) -> str:
    """Names the band a legacy rule set audit score falls in."""
    if score < 29.0:
        return "medium"
    if score < 40.2:
        return "ok"
    if score < 49.7:
        return "elevated"
    if score < 52.7:
        return "watch"
    return "critical"


def legacy_rule_set_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_rule_set_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
