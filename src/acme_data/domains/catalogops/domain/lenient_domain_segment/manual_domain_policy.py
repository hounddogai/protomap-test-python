"""Manual domain policies: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualDomainPolicyStatus(StrEnum):
    """Where a manual domain policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualDomainPolicy:
    """A manual domain policy as the domain team keeps it."""

    code: str
    title: str
    margin: float
    region: str
    budget: float
    minimum: float
    status: ManualDomainPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDomainPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualDomainPolicyStatus) -> bool:
        match self.status:
            case ManualDomainPolicyStatus.PROPOSED:
                match next_:
                    case ManualDomainPolicyStatus.REJECTED:
                        return True
                return False
            case ManualDomainPolicyStatus.APPROVED:
                match next_:
                    case ManualDomainPolicyStatus.REJECTED | ManualDomainPolicyStatus.WITHDRAWN:
                        return True
                return False
            case ManualDomainPolicyStatus.REJECTED:
                match next_:
                    case ManualDomainPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDomainPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual domain policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.minimum * self.margin, 2)

    def copy(self) -> ManualDomainPolicy:
        return ManualDomainPolicy(
            code=self.code,
            title=self.title,
            margin=self.margin,
            region=self.region,
            budget=self.budget,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_domain_policy(code: str, title: str) -> ManualDomainPolicy:
    """Starts a manual domain policy in status proposed."""
    return ManualDomainPolicy(
        code=code,
        title=title,
        margin=0.0,
        region="",
        budget=0.0,
        minimum=0.0,
        status=ManualDomainPolicyStatus.PROPOSED,
    )


class ManualDomainPolicyRule(Protocol):
    """A rule a manual domain policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualDomainPolicy) -> list[str]: ...


@dataclass
class ManualDomainPolicyRequiredTitleRule:
    message: str

    def check(self, item: ManualDomainPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDomainPolicyRegionLengthRule:
    max_length: int

    def check(self, item: ManualDomainPolicy) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDomainPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualDomainPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDomainPolicyCodeLengthRule:
    max_length: int

    def check(self, item: ManualDomainPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDomainPolicyBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ManualDomainPolicy) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ManualDomainPolicyTitleLengthRule:
    max_length: int

    def check(self, item: ManualDomainPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDomainPolicyValidator:
    """Runs every rule of a manual domain policy."""

    rules: list[ManualDomainPolicyRule]

    def validate(self, item: ManualDomainPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDomainPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDomainPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_domain_policy_validator() -> ManualDomainPolicyValidator:
    return ManualDomainPolicyValidator(
        rules=[ManualDomainPolicyRequiredTitleRule(message="manual domain policy needs an entry"), ManualDomainPolicyRegionLengthRule(max_length=64), ManualDomainPolicyMarginRangeRule(min=9.8, max=440.8), ManualDomainPolicyCodeLengthRule(max_length=16), ManualDomainPolicyBudgetRangeRule(min=0.4, max=334.0), ManualDomainPolicyTitleLengthRule(max_length=1000)],
    )


class ManualDomainPolicyStore(Protocol):
    """Keeps manual domain policies by code."""

    def find(self, code: str) -> ManualDomainPolicy | None: ...

    def save(self, item: ManualDomainPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDomainPolicy]: ...


@dataclass
class MemoryManualDomainPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDomainPolicy]
    order: list[str]

    def find(self, code: str) -> ManualDomainPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDomainPolicy) -> None:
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

    def list(self) -> list[ManualDomainPolicy]:
        out: list[ManualDomainPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_domain_policy_store() -> ManualDomainPolicyStore:
    return MemoryManualDomainPolicyStore(items={}, order=[])


@dataclass
class CachedManualDomainPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDomainPolicyStore
    entries: dict[str, ManualDomainPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDomainPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDomainPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDomainPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDomainPolicy]:
        return self.inner.list()


def new_cached_manual_domain_policy_store(
    inner: MemoryManualDomainPolicyStore,
    ttl: int,
    clock: Clock,
) -> ManualDomainPolicyStore:
    return CachedManualDomainPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDomainPolicyQuery:
    """Selects manual domain policies. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDomainPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDomainPolicy]) -> list[ManualDomainPolicy]:
        matched: list[ManualDomainPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_domain_policies(
    store: ManualDomainPolicyStore,
    query: ManualDomainPolicyQuery,
) -> list[ManualDomainPolicy]:
    return query.apply(store.list())


@dataclass
class ManualDomainPolicyManager:
    """Moves manual domain policies through their life cycle and keeps a journal of what it did."""

    store: ManualDomainPolicyStore
    validator: ManualDomainPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual domain policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDomainPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual domain policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDomainPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_domain_policy_manager(store: ManualDomainPolicyStore, clock: Clock) -> ManualDomainPolicyManager:
    return ManualDomainPolicyManager(
        store=store,
        validator=default_manual_domain_policy_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_domain_policy(score: float) -> str:
    """Names the band a manual domain policy score falls in."""
    if score < 2.7:
        return "elevated"
    if score < 13.9:
        return "critical"
    if score < 94.9:
        return "ok"
    return "minimal"


def manual_domain_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_domain_policy_code(code: str) -> str:
    """Puts a manual domain policy code in its canonical MDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDP-"):
        return clean
    return f"MDP-{clean.replace(' ', '-')}"
