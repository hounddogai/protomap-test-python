"""Regional classification policies: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.window.regional_glossary_term_cycle import (
    RegionalGlossaryTermCycle,
    regional_glossary_term_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalClassificationPolicyStatus(StrEnum):
    """Where a regional classification policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalClassificationPolicy:
    """One regional classification policy, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    description: str
    null_ratio: float
    currency: str
    timezone: str
    pinned: bool
    threshold: float
    schema_version: int
    tags: list[str]
    status: RegionalClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationPolicyStatus) -> bool:
        match self.status:
            case RegionalClassificationPolicyStatus.REQUESTED:
                match next_:
                    case RegionalClassificationPolicyStatus.GRANTED:
                        return True
                return False
            case RegionalClassificationPolicyStatus.GRANTED:
                match next_:
                    case RegionalClassificationPolicyStatus.REVOKED | RegionalClassificationPolicyStatus.EXPIRED:
                        return True
                return False
            case RegionalClassificationPolicyStatus.REVOKED:
                return next_ == RegionalClassificationPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.schema_version) * self.null_ratio, 2)

    def copy(self) -> RegionalClassificationPolicy:
        return RegionalClassificationPolicy(
            code=self.code,
            label=self.label,
            country=self.country,
            description=self.description,
            null_ratio=self.null_ratio,
            currency=self.currency,
            timezone=self.timezone,
            pinned=self.pinned,
            threshold=self.threshold,
            schema_version=self.schema_version,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_classification_policy(code: str, label: str) -> RegionalClassificationPolicy:
    """Starts a regional classification policy in status requested."""
    return RegionalClassificationPolicy(
        code=code,
        label=label,
        country="",
        description="",
        null_ratio=0.0,
        currency="",
        timezone="",
        pinned=False,
        threshold=0.0,
        schema_version=0,
        tags=[],
        status=RegionalClassificationPolicyStatus.REQUESTED,
    )


class RegionalClassificationPolicyRule(Protocol):
    """A rule a regional classification policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalClassificationPolicy) -> list[str]: ...


@dataclass
class RegionalClassificationPolicyDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalClassificationPolicyRequiredDescriptionRule:
    message: str

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationPolicyCountryLengthRule:
    max_length: int

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalClassificationPolicyRequiredCountryRule:
    message: str

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationPolicyCodeLengthRule:
    max_length: int

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalClassificationPolicyPinnedGuardRule:
    limit: float

    def check(self, item: RegionalClassificationPolicy) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalClassificationPolicyValidator:
    """Runs every rule of a regional classification policy."""

    rules: list[RegionalClassificationPolicyRule]

    def validate(self, item: RegionalClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_classification_policy_validator() -> RegionalClassificationPolicyValidator:
    return RegionalClassificationPolicyValidator(
        rules=[RegionalClassificationPolicyDescriptionLengthRule(max_length=255), RegionalClassificationPolicyRequiredDescriptionRule(message="regional classification policy needs an entry"), RegionalClassificationPolicyCountryLengthRule(max_length=80), RegionalClassificationPolicyRequiredCountryRule(message="regional classification policy needs a value"), RegionalClassificationPolicyCodeLengthRule(max_length=16), RegionalClassificationPolicyPinnedGuardRule(limit=7.1)],
    )


class RegionalClassificationPolicyStore(Protocol):
    """Keeps regional classification policies by code."""

    def find(self, code: str) -> RegionalClassificationPolicy | None: ...

    def save(self, item: RegionalClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationPolicy]: ...


@dataclass
class MemoryRegionalClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationPolicy) -> None:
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

    def list(self) -> list[RegionalClassificationPolicy]:
        out: list[RegionalClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_policy_store() -> RegionalClassificationPolicyStore:
    return MemoryRegionalClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationPolicyStore
    entries: dict[str, RegionalClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationPolicy]:
        return self.inner.list()


def new_cached_regional_classification_policy_store(
    inner: MemoryRegionalClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationPolicyStore:
    return CachedRegionalClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationPolicyQuery:
    """Selects regional classification policies. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationPolicy]) -> list[RegionalClassificationPolicy]:
        matched: list[RegionalClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_policies(
    store: RegionalClassificationPolicyStore,
    query: RegionalClassificationPolicyQuery,
) -> list[RegionalClassificationPolicy]:
    return query.apply(store.list())


@dataclass
class RegionalClassificationPolicyService:
    """Moves regional classification policies through their life cycle and keeps a journal of what it did."""

    store: RegionalClassificationPolicyStore
    validator: RegionalClassificationPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalClassificationPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalClassificationPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_classification_policy_service(
    store: RegionalClassificationPolicyStore,
    clock: Clock,
) -> RegionalClassificationPolicyService:
    return RegionalClassificationPolicyService(
        store=store,
        validator=default_regional_classification_policy_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_classification_policy(score: float) -> str:
    """Names the band a regional classification policy score falls in."""
    if score < 20.9:
        return "elevated"
    if score < 80.3:
        return "ok"
    if score < 84.2:
        return "critical"
    if score < 92.2:
        return "minimal"
    return "medium"


def merge_regional_classification_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_classification_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_glossary_term_cycles_for_policy(items: list[RegionalGlossaryTermCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_classification_policies_from_cycle(
    items: list[RegionalGlossaryTermCycle],
) -> list[RegionalClassificationPolicy]:
    out: list[RegionalClassificationPolicy] = []
    for item in items:
        derived = new_regional_classification_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_regional_classification_policy(item: RegionalClassificationPolicy) -> float:
    return regional_glossary_term_cycle_weight(7, True)
