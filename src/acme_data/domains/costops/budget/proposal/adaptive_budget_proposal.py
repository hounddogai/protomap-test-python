"""Adaptive budget proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveBudgetProposalStatus(StrEnum):
    """Where a adaptive budget proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveBudgetProposal:
    """A adaptive budget proposal. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    maximum: float
    budget: float
    score: float
    updated_at: int
    discount: float
    sequence: int
    category: str
    status: AdaptiveBudgetProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBudgetProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBudgetProposalStatus) -> bool:
        match self.status:
            case AdaptiveBudgetProposalStatus.PLANNED:
                match next_:
                    case AdaptiveBudgetProposalStatus.CANCELLED:
                        return True
                return False
            case AdaptiveBudgetProposalStatus.SCHEDULED:
                match next_:
                    case AdaptiveBudgetProposalStatus.CANCELLED:
                        return True
                return False
            case AdaptiveBudgetProposalStatus.IN_PROGRESS:
                return next_ == AdaptiveBudgetProposalStatus.COMPLETED or next_ == AdaptiveBudgetProposalStatus.CANCELLED
            case AdaptiveBudgetProposalStatus.COMPLETED:
                match next_:
                    case AdaptiveBudgetProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveBudgetProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive budget proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive budget proposal'} {self.code}"

    def projected_load(self) -> float:
        return round(self.maximum * float(self.updated_at), 2)

    def copy(self) -> AdaptiveBudgetProposal:
        return AdaptiveBudgetProposal(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            maximum=self.maximum,
            budget=self.budget,
            score=self.score,
            updated_at=self.updated_at,
            discount=self.discount,
            sequence=self.sequence,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_budget_proposal(code: str, name: str) -> AdaptiveBudgetProposal:
    """Starts a adaptive budget proposal in status planned."""
    return AdaptiveBudgetProposal(
        code=code,
        name=name,
        owner_team="",
        maximum=0.0,
        budget=0.0,
        score=0.0,
        updated_at=0,
        discount=0.0,
        sequence=0,
        category="",
        status=AdaptiveBudgetProposalStatus.PLANNED,
    )


class AdaptiveBudgetProposalRule(Protocol):
    """A rule a adaptive budget proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveBudgetProposal) -> list[str]: ...


@dataclass
class AdaptiveBudgetProposalNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveBudgetProposalCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveBudgetProposalUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveBudgetProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class AdaptiveBudgetProposalRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBudgetProposalRequiredNameRule:
    message: str

    def check(self, item: AdaptiveBudgetProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveBudgetProposalValidator:
    """Runs every rule of a adaptive budget proposal."""

    rules: list[AdaptiveBudgetProposalRule]

    def validate(self, item: AdaptiveBudgetProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveBudgetProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveBudgetProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_budget_proposal_validator() -> AdaptiveBudgetProposalValidator:
    return AdaptiveBudgetProposalValidator(
        rules=[AdaptiveBudgetProposalNameLengthRule(max_length=16), AdaptiveBudgetProposalCodePrefixRule(prefix="OPS"), AdaptiveBudgetProposalUpdatedAtRangeRule(min=32, max=1000), AdaptiveBudgetProposalAllowedNameRule(allowed=["pending", "regional", "global"]), AdaptiveBudgetProposalRequiredCategoryRule(message="adaptive budget proposal needs a value"), AdaptiveBudgetProposalRequiredNameRule(message="adaptive budget proposal needs this field")],
    )


class AdaptiveBudgetProposalStore(Protocol):
    """Keeps adaptive budget proposals by code."""

    def find(self, code: str) -> AdaptiveBudgetProposal | None: ...

    def save(self, item: AdaptiveBudgetProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBudgetProposal]: ...


@dataclass
class MemoryAdaptiveBudgetProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBudgetProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveBudgetProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBudgetProposal) -> None:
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

    def list(self) -> list[AdaptiveBudgetProposal]:
        out: list[AdaptiveBudgetProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_budget_proposal_store() -> AdaptiveBudgetProposalStore:
    return MemoryAdaptiveBudgetProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveBudgetProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBudgetProposalStore
    entries: dict[str, AdaptiveBudgetProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBudgetProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBudgetProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBudgetProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBudgetProposal]:
        return self.inner.list()


def new_cached_adaptive_budget_proposal_store(
    inner: MemoryAdaptiveBudgetProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBudgetProposalStore:
    return CachedAdaptiveBudgetProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBudgetProposalQuery:
    """Selects adaptive budget proposals. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBudgetProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBudgetProposal]) -> list[AdaptiveBudgetProposal]:
        matched: list[AdaptiveBudgetProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_budget_proposals(
    store: AdaptiveBudgetProposalStore,
    query: AdaptiveBudgetProposalQuery,
) -> list[AdaptiveBudgetProposal]:
    return query.apply(store.list())


@dataclass
class AdaptiveBudgetProposalView:
    """How screens and exports show a adaptive budget proposal."""

    code: str
    name_text: str
    owner_team_text: str
    maximum: str
    budget: str
    score: str
    updated_at: str
    discount_text: str
    sequence: str
    category: str
    status_label: str


def to_adaptive_budget_proposal_view(item: AdaptiveBudgetProposal) -> AdaptiveBudgetProposalView:
    return AdaptiveBudgetProposalView(
        code=item.code,
        name_text=item.name,
        owner_team_text=item.owner_team,
        maximum=format(item.maximum, ".2f"),
        budget=format(item.budget, ".2f"),
        score=format(item.score, ".2f"),
        updated_at=str(item.updated_at),
        discount_text=format(item.discount, ".2f"),
        sequence=str(item.sequence),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_budget_proposal_views(items: list[AdaptiveBudgetProposal]) -> list[AdaptiveBudgetProposalView]:
    views: list[AdaptiveBudgetProposalView] = []
    for item in items:
        views.append(to_adaptive_budget_proposal_view(item))
    return views


def sum_adaptive_budget_proposal_view(view: AdaptiveBudgetProposalView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_budget = float(view.budget)
    parsed_score = float(view.score)
    return parsed_maximum + parsed_budget + parsed_score


@dataclass
class AdaptiveBudgetProposalService:
    """Moves adaptive budget proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveBudgetProposalStore
    validator: AdaptiveBudgetProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive budget proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveBudgetProposalStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive budget proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveBudgetProposalStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_adaptive_budget_proposal_service(
    store: AdaptiveBudgetProposalStore,
    clock: Clock,
) -> AdaptiveBudgetProposalService:
    return AdaptiveBudgetProposalService(
        store=store,
        validator=default_adaptive_budget_proposal_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_budget_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37292.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37292.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_budget_proposal_code(code: str) -> str:
    """Puts a adaptive budget proposal code in its canonical ABP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ABP-"):
        return clean
    return f"ABP-{clean.replace(' ', '-')}"


def classify_adaptive_budget_proposal(score: float) -> str:
    """Names the band a adaptive budget proposal score falls in."""
    if score < 44.0:
        return "critical"
    if score < 84.3:
        return "ok"
    if score < 90.8:
        return "elevated"
    return "minimal"


def adaptive_budget_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
