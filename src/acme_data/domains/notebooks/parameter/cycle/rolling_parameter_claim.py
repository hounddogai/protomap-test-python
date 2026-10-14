"""Rolling parameter claims: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.adaptive_parameter_score.parameter_snapshot import ParameterSnapshot
from acme_data.domains.notebooks.parameter.adaptive_parameter_score.seasonal_parameter_rule import (
    classify_seasonal_parameter_rule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RollingParameterClaimStatus(StrEnum):
    """Where a rolling parameter claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingParameterClaim:
    """A rolling parameter claim as the parameter team keeps it."""

    code: str
    title: str
    phone: str
    archived: bool
    priority: int
    status: RollingParameterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingParameterClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingParameterClaimStatus) -> bool:
        match self.status:
            case RollingParameterClaimStatus.DRAFT:
                match next_:
                    case RollingParameterClaimStatus.ACTIVE | RollingParameterClaimStatus.CLOSED:
                        return True
                return False
            case RollingParameterClaimStatus.PENDING:
                match next_:
                    case RollingParameterClaimStatus.SUSPENDED | RollingParameterClaimStatus.CLOSED:
                        return True
                return False
            case RollingParameterClaimStatus.ACTIVE:
                return next_ == RollingParameterClaimStatus.SUSPENDED
            case RollingParameterClaimStatus.SUSPENDED:
                match next_:
                    case RollingParameterClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingParameterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling parameter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling parameter claim'} {self.code}"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> RollingParameterClaim:
        return RollingParameterClaim(
            code=self.code,
            title=self.title,
            phone=self.phone,
            archived=self.archived,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_parameter_claim(code: str, title: str) -> RollingParameterClaim:
    """Starts a rolling parameter claim in status draft."""
    return RollingParameterClaim(
        code=code,
        title=title,
        phone="",
        archived=False,
        priority=0,
        status=RollingParameterClaimStatus.DRAFT,
    )


class RollingParameterClaimRule(Protocol):
    """A rule a rolling parameter claim must pass. Check returns its problems, or none."""

    def check(self, item: RollingParameterClaim) -> list[str]: ...


@dataclass
class RollingParameterClaimArchivedGuardRule:
    limit: int

    def check(self, item: RollingParameterClaim) -> list[str]:
        if item.archived and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while archived"]
        return []


@dataclass
class RollingParameterClaimRequiredPhoneRule:
    message: str

    def check(self, item: RollingParameterClaim) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingParameterClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingParameterClaim) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingParameterClaimRequiredTitleRule:
    message: str

    def check(self, item: RollingParameterClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingParameterClaimCodePrefixRule:
    prefix: str

    def check(self, item: RollingParameterClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingParameterClaimTitleLengthRule:
    max_length: int

    def check(self, item: RollingParameterClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterClaimValidator:
    """Runs every rule of a rolling parameter claim."""

    rules: list[RollingParameterClaimRule]

    def validate(self, item: RollingParameterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingParameterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingParameterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_parameter_claim_validator() -> RollingParameterClaimValidator:
    return RollingParameterClaimValidator(
        rules=[RollingParameterClaimArchivedGuardRule(limit=255), RollingParameterClaimRequiredPhoneRule(message="rolling parameter claim needs this field"), RollingParameterClaimPriorityRangeRule(min=32, max=80), RollingParameterClaimRequiredTitleRule(message="rolling parameter claim needs an entry"), RollingParameterClaimCodePrefixRule(prefix="OPS"), RollingParameterClaimTitleLengthRule(max_length=80)],
    )


class RollingParameterClaimStore(Protocol):
    """Keeps rolling parameter claims by code."""

    def find(self, code: str) -> RollingParameterClaim | None: ...

    def save(self, item: RollingParameterClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingParameterClaim]: ...


@dataclass
class MemoryRollingParameterClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingParameterClaim]
    order: list[str]

    def find(self, code: str) -> RollingParameterClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingParameterClaim) -> None:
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

    def list(self) -> list[RollingParameterClaim]:
        out: list[RollingParameterClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_parameter_claim_store() -> RollingParameterClaimStore:
    return MemoryRollingParameterClaimStore(items={}, order=[])


@dataclass
class CachedRollingParameterClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingParameterClaimStore
    entries: dict[str, RollingParameterClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingParameterClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingParameterClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingParameterClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingParameterClaim]:
        return self.inner.list()


def new_cached_rolling_parameter_claim_store(
    inner: MemoryRollingParameterClaimStore,
    ttl: int,
    clock: Clock,
) -> RollingParameterClaimStore:
    return CachedRollingParameterClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingParameterClaimQuery:
    """Selects rolling parameter claims. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingParameterClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingParameterClaim]) -> list[RollingParameterClaim]:
        matched: list[RollingParameterClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_parameter_claims(
    store: RollingParameterClaimStore,
    query: RollingParameterClaimQuery,
) -> list[RollingParameterClaim]:
    return query.apply(store.list())


@dataclass
class RollingParameterClaimView:
    """How screens and exports show a rolling parameter claim."""

    code: str
    title: str
    phone: str
    archived: str
    priority_text: str
    status_label: str


def to_rolling_parameter_claim_view(item: RollingParameterClaim) -> RollingParameterClaimView:
    return RollingParameterClaimView(
        code=item.code,
        title=truncate(item.title, 80),
        phone=item.phone,
        archived=f"{item.archived}",
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_parameter_claim_views(items: list[RollingParameterClaim]) -> list[RollingParameterClaimView]:
    views: list[RollingParameterClaimView] = []
    for item in items:
        views.append(to_rolling_parameter_claim_view(item))
    return views


def sum_rolling_parameter_claim_view(view: RollingParameterClaimView) -> float:
    parsed_priority = int(view.priority_text)
    return float(parsed_priority)


@dataclass
class RollingParameterClaimDesk:
    """Moves rolling parameter claims through their life cycle and keeps a journal of what it did."""

    store: RollingParameterClaimStore
    validator: RollingParameterClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingParameterClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingParameterClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_rolling_parameter_claim_desk(store: RollingParameterClaimStore, clock: Clock) -> RollingParameterClaimDesk:
    return RollingParameterClaimDesk(
        store=store,
        validator=default_rolling_parameter_claim_validator(),
        clock=clock,
        journal=[],
    )


def rolling_parameter_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35340.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35340.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_parameter_claim(score: float) -> str:
    """Names the band a rolling parameter claim score falls in."""
    if score < 82.9:
        return "low"
    if score < 89.5:
        return "critical"
    return "watch"


def summarize_parameter_snapshots_for_claim(items: list[ParameterSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_rolling_parameter_claims_from_snapshot(items: list[ParameterSnapshot]) -> list[RollingParameterClaim]:
    out: list[RollingParameterClaim] = []
    for item in items:
        derived = new_rolling_parameter_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_rolling_parameter_claim_extra(item: RollingParameterClaim) -> str:
    return classify_seasonal_parameter_rule(item.measured_value())
