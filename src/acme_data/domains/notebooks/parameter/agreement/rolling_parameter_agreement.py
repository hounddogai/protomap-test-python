"""Rolling parameter agreements: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingParameterAgreementStatus(StrEnum):
    """Where a rolling parameter agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingParameterAgreement:
    """One rolling parameter agreement, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    ends_at: int
    updated_at: int
    rate: float
    version: int
    status: RollingParameterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingParameterAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingParameterAgreementStatus) -> bool:
        match self.status:
            case RollingParameterAgreementStatus.PLANNED:
                return next_ == RollingParameterAgreementStatus.SCHEDULED or next_ == RollingParameterAgreementStatus.CANCELLED
            case RollingParameterAgreementStatus.SCHEDULED:
                match next_:
                    case RollingParameterAgreementStatus.COMPLETED | RollingParameterAgreementStatus.CANCELLED:
                        return True
                return False
            case RollingParameterAgreementStatus.IN_PROGRESS:
                return next_ == RollingParameterAgreementStatus.COMPLETED
            case RollingParameterAgreementStatus.COMPLETED:
                return next_ == RollingParameterAgreementStatus.CANCELLED
        return False

    def move_to(self, next_: RollingParameterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling parameter agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'rolling parameter agreement'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> RollingParameterAgreement:
        return RollingParameterAgreement(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            rate=self.rate,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_parameter_agreement(code: str, name: str) -> RollingParameterAgreement:
    """Starts a rolling parameter agreement in status planned."""
    return RollingParameterAgreement(
        code=code,
        name=name,
        owner_team="",
        ends_at=0,
        updated_at=0,
        rate=0.0,
        version=0,
        status=RollingParameterAgreementStatus.PLANNED,
    )


class RollingParameterAgreementRule(Protocol):
    """A rule a rolling parameter agreement must pass. Check returns its problems, or none."""

    def check(self, item: RollingParameterAgreement) -> list[str]: ...


@dataclass
class RollingParameterAgreementNameLengthRule:
    max_length: int

    def check(self, item: RollingParameterAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterAgreementRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingParameterAgreement) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingParameterAgreementOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingParameterAgreement) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterAgreementCodePrefixRule:
    prefix: str

    def check(self, item: RollingParameterAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingParameterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: RollingParameterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterAgreementValidator:
    """Runs every rule of a rolling parameter agreement."""

    rules: list[RollingParameterAgreementRule]

    def validate(self, item: RollingParameterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingParameterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingParameterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_parameter_agreement_validator() -> RollingParameterAgreementValidator:
    return RollingParameterAgreementValidator(
        rules=[RollingParameterAgreementNameLengthRule(max_length=255), RollingParameterAgreementRequiredOwnerTeamRule(message="rolling parameter agreement needs a value"), RollingParameterAgreementOwnerTeamLengthRule(max_length=86400), RollingParameterAgreementCodePrefixRule(prefix="REF"), RollingParameterAgreementCodeLengthRule(max_length=255)],
    )


class RollingParameterAgreementStore(Protocol):
    """Keeps rolling parameter agreements by code."""

    def find(self, code: str) -> RollingParameterAgreement | None: ...

    def save(self, item: RollingParameterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingParameterAgreement]: ...


@dataclass
class MemoryRollingParameterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingParameterAgreement]
    order: list[str]

    def find(self, code: str) -> RollingParameterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingParameterAgreement) -> None:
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

    def list(self) -> list[RollingParameterAgreement]:
        out: list[RollingParameterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_parameter_agreement_store() -> RollingParameterAgreementStore:
    return MemoryRollingParameterAgreementStore(items={}, order=[])


@dataclass
class CachedRollingParameterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingParameterAgreementStore
    entries: dict[str, RollingParameterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingParameterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingParameterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingParameterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingParameterAgreement]:
        return self.inner.list()


def new_cached_rolling_parameter_agreement_store(
    inner: MemoryRollingParameterAgreementStore,
    ttl: int,
    clock: Clock,
) -> RollingParameterAgreementStore:
    return CachedRollingParameterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingParameterAgreementQuery:
    """Selects rolling parameter agreements. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingParameterAgreement) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingParameterAgreement]) -> list[RollingParameterAgreement]:
        matched: list[RollingParameterAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_parameter_agreements(
    store: RollingParameterAgreementStore,
    query: RollingParameterAgreementQuery,
) -> list[RollingParameterAgreement]:
    return query.apply(store.list())


@dataclass
class RollingParameterAgreementView:
    """How screens and exports show a rolling parameter agreement."""

    code: str
    name: str
    owner_team: str
    ends_at_text: str
    updated_at: str
    rate: str
    version_text: str
    status_label: str


def to_rolling_parameter_agreement_view(item: RollingParameterAgreement) -> RollingParameterAgreementView:
    return RollingParameterAgreementView(
        code=truncate(item.code, 64),
        name=item.name,
        owner_team=truncate(item.owner_team, 64),
        ends_at_text=str(item.ends_at),
        updated_at=str(item.updated_at),
        rate=format(item.rate, ".2f"),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_parameter_agreement_views(
    items: list[RollingParameterAgreement],
) -> list[RollingParameterAgreementView]:
    views: list[RollingParameterAgreementView] = []
    for item in items:
        views.append(to_rolling_parameter_agreement_view(item))
    return views


def sum_rolling_parameter_agreement_view(view: RollingParameterAgreementView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + float(parsed_updated_at) + parsed_rate


@dataclass
class RollingParameterAgreementWorkflow:
    """Moves rolling parameter agreements through their life cycle and keeps a journal of what it did."""

    store: RollingParameterAgreementStore
    validator: RollingParameterAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingParameterAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingParameterAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_rolling_parameter_agreement_workflow(
    store: RollingParameterAgreementStore,
    clock: Clock,
) -> RollingParameterAgreementWorkflow:
    return RollingParameterAgreementWorkflow(
        store=store,
        validator=default_rolling_parameter_agreement_validator(),
        clock=clock,
        journal=[],
    )


def rolling_parameter_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81777.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81777.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_parameter_agreement(score: float) -> str:
    """Names the band a rolling parameter agreement score falls in."""
    if score < 33.3:
        return "watch"
    if score < 34.7:
        return "elevated"
    if score < 55.6:
        return "ok"
    if score < 79.8:
        return "low"
    return "medium"


def normalize_rolling_parameter_agreement_code(code: str) -> str:
    """Puts a rolling parameter agreement code in its canonical RPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPA-"):
        return clean
    return f"RPA-{clean.replace(' ', '-')}"


def rolling_parameter_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
