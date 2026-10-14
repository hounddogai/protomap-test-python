"""Regional variant variances: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalVariantVarianceStatus(StrEnum):
    """Where a regional variant variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalVariantVariance:
    """The record of a regional variant variance and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    owner_id: str
    amount: float
    column: str
    priority: int
    budget: float
    timezone: str
    status: RegionalVariantVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalVariantVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalVariantVarianceStatus) -> bool:
        match self.status:
            case RegionalVariantVarianceStatus.CREATED:
                return next_ == RegionalVariantVarianceStatus.PUBLISHED
            case RegionalVariantVarianceStatus.VALIDATED:
                match next_:
                    case RegionalVariantVarianceStatus.PUBLISHED | RegionalVariantVarianceStatus.RETIRED:
                        return True
                return False
            case RegionalVariantVarianceStatus.PUBLISHED:
                match next_:
                    case RegionalVariantVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalVariantVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional variant variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.priority) * self.budget, 2)

    def copy(self) -> RegionalVariantVariance:
        return RegionalVariantVariance(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            owner_id=self.owner_id,
            amount=self.amount,
            column=self.column,
            priority=self.priority,
            budget=self.budget,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_variant_variance(code: str, name: str) -> RegionalVariantVariance:
    """Starts a regional variant variance in status created."""
    return RegionalVariantVariance(
        code=code,
        name=name,
        attributes={},
        owner_id="",
        amount=0.0,
        column="",
        priority=0,
        budget=0.0,
        timezone="",
        status=RegionalVariantVarianceStatus.CREATED,
    )


class RegionalVariantVarianceRule(Protocol):
    """A rule a regional variant variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalVariantVariance) -> list[str]: ...


@dataclass
class RegionalVariantVarianceRequiredOwnerIdRule:
    message: str

    def check(self, item: RegionalVariantVariance) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantVarianceBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalVariantVariance) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalVariantVarianceRequiredColumnRule:
    message: str

    def check(self, item: RegionalVariantVariance) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantVariancePriorityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalVariantVariance) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class RegionalVariantVarianceRequiredNameRule:
    message: str

    def check(self, item: RegionalVariantVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalVariantVarianceAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: RegionalVariantVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is stale"]
        return []


@dataclass
class RegionalVariantVarianceValidator:
    """Runs every rule of a regional variant variance."""

    rules: list[RegionalVariantVarianceRule]

    def validate(self, item: RegionalVariantVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalVariantVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalVariantVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_variant_variance_validator() -> RegionalVariantVarianceValidator:
    return RegionalVariantVarianceValidator(
        rules=[RegionalVariantVarianceRequiredOwnerIdRule(message="regional variant variance needs a value"), RegionalVariantVarianceBudgetRangeRule(min=9.3, max=65.6), RegionalVariantVarianceRequiredColumnRule(message="regional variant variance needs an entry"), RegionalVariantVariancePriorityRangeRule(min=64, max=120), RegionalVariantVarianceRequiredNameRule(message="regional variant variance needs an entry"), RegionalVariantVarianceAllowedTimezoneRule(allowed=["primary", "manual"])],
    )


class RegionalVariantVarianceStore(Protocol):
    """Keeps regional variant variances by code."""

    def find(self, code: str) -> RegionalVariantVariance | None: ...

    def save(self, item: RegionalVariantVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalVariantVariance]: ...


@dataclass
class MemoryRegionalVariantVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalVariantVariance]
    order: list[str]

    def find(self, code: str) -> RegionalVariantVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalVariantVariance) -> None:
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

    def list(self) -> list[RegionalVariantVariance]:
        out: list[RegionalVariantVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_variant_variance_store() -> RegionalVariantVarianceStore:
    return MemoryRegionalVariantVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalVariantVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalVariantVarianceStore
    entries: dict[str, RegionalVariantVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalVariantVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalVariantVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalVariantVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalVariantVariance]:
        return self.inner.list()


def new_cached_regional_variant_variance_store(
    inner: MemoryRegionalVariantVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalVariantVarianceStore:
    return CachedRegionalVariantVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalVariantVarianceQuery:
    """Selects regional variant variances. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalVariantVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalVariantVariance]) -> list[RegionalVariantVariance]:
        matched: list[RegionalVariantVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_variant_variances(
    store: RegionalVariantVarianceStore,
    query: RegionalVariantVarianceQuery,
) -> list[RegionalVariantVariance]:
    return query.apply(store.list())


@dataclass
class RegionalVariantVarianceDesk:
    """Moves regional variant variances through their life cycle and keeps a journal of what it did."""

    store: RegionalVariantVarianceStore
    validator: RegionalVariantVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalVariantVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional variant variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalVariantVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_regional_variant_variance_desk(
    store: RegionalVariantVarianceStore,
    clock: Clock,
) -> RegionalVariantVarianceDesk:
    return RegionalVariantVarianceDesk(
        store=store,
        validator=default_regional_variant_variance_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_variant_variance_code(code: str) -> str:
    """Puts a regional variant variance code in its canonical RVV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVV-"):
        return clean
    return f"RVV-{clean.replace(' ', '-')}"


def regional_variant_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
