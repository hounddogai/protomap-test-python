"""Steward digests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StewardDigestStatus(StrEnum):
    """Where a steward digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardDigest:
    """One steward digest, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    phone: str
    owner_id: str
    budget: float
    external_ref: str
    currency: str
    region: str
    status: StewardDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardDigestStatus) -> bool:
        match self.status:
            case StewardDigestStatus.PROPOSED:
                match next_:
                    case StewardDigestStatus.APPROVED | StewardDigestStatus.WITHDRAWN:
                        return True
                return False
            case StewardDigestStatus.APPROVED:
                match next_:
                    case StewardDigestStatus.REJECTED:
                        return True
                return False
            case StewardDigestStatus.REJECTED:
                match next_:
                    case StewardDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StewardDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward digest'} {self.code}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> StewardDigest:
        return StewardDigest(
            code=self.code,
            name=self.name,
            category=self.category,
            phone=self.phone,
            owner_id=self.owner_id,
            budget=self.budget,
            external_ref=self.external_ref,
            currency=self.currency,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_digest(code: str, name: str) -> StewardDigest:
    """Starts a steward digest in status proposed."""
    return StewardDigest(
        code=code,
        name=name,
        category="",
        phone="",
        owner_id="",
        budget=0.0,
        external_ref="",
        currency="",
        region="",
        status=StewardDigestStatus.PROPOSED,
    )


class StewardDigestRule(Protocol):
    """A rule a steward digest must pass. Check returns its problems, or none."""

    def check(self, item: StewardDigest) -> list[str]: ...


@dataclass
class StewardDigestPhoneLengthRule:
    max_length: int

    def check(self, item: StewardDigest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardDigestCategoryLengthRule:
    max_length: int

    def check(self, item: StewardDigest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardDigestRequiredCategoryRule:
    message: str

    def check(self, item: StewardDigest) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardDigestAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: StewardDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class StewardDigestValidator:
    """Runs every rule of a steward digest."""

    rules: list[StewardDigestRule]

    def validate(self, item: StewardDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_digest_validator() -> StewardDigestValidator:
    return StewardDigestValidator(
        rules=[StewardDigestPhoneLengthRule(max_length=1000), StewardDigestCategoryLengthRule(max_length=120), StewardDigestRequiredCategoryRule(message="steward digest needs a value"), StewardDigestAllowedExternalRefRule(allowed=["lenient"])],
    )


class StewardDigestStore(Protocol):
    """Keeps steward digests by code."""

    def find(self, code: str) -> StewardDigest | None: ...

    def save(self, item: StewardDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardDigest]: ...


@dataclass
class MemoryStewardDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardDigest]
    order: list[str]

    def find(self, code: str) -> StewardDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardDigest) -> None:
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

    def list(self) -> list[StewardDigest]:
        out: list[StewardDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_digest_store() -> StewardDigestStore:
    return MemoryStewardDigestStore(items={}, order=[])


@dataclass
class CachedStewardDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardDigestStore
    entries: dict[str, StewardDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardDigest]:
        return self.inner.list()


def new_cached_steward_digest_store(inner: MemoryStewardDigestStore, ttl: int, clock: Clock) -> StewardDigestStore:
    return CachedStewardDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardDigestQuery:
    """Selects steward digests. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardDigest]) -> list[StewardDigest]:
        matched: list[StewardDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_digests(store: StewardDigestStore, query: StewardDigestQuery) -> list[StewardDigest]:
    return query.apply(store.list())


class StewardDigestAdjuster(Protocol):
    """One step of the steward digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardDigest, value: float) -> float: ...


@dataclass
class CapStewardDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStewardDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryStewardDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StewardDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStewardDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStewardDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardDigestEngine:
    """Runs the steward digest steps in order and keeps a trace of each."""

    steps: list[StewardDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_digest_engine(flags: Registry) -> StewardDigestEngine:
    return StewardDigestEngine(
        steps=[CapStewardDigestAdjuster(cap=43437.0), RoundingStewardDigestAdjuster(step=0.1), CategoryStewardDigestAdjuster(factors={"west": 1.34}), TieredStewardDigestAdjuster(bounds=[1803.0, 3492.0, 4209.0, 8611.0], rates=[1.1, 1.1, 1.13, 0.85]), FlaggedStewardDigestAdjuster(flags=flags, flag="steward-digest-lenient", percent=-3.3)],
        trace=[],
        floor=2.4,
        ceiling=69668.6,
    )


@dataclass
class StewardDigestView:
    """How screens and exports show a steward digest."""

    code: str
    name_text: str
    category_text: str
    phone: str
    owner_id_text: str
    budget: str
    external_ref_text: str
    currency: str
    region: str
    status_label: str


def to_steward_digest_view(item: StewardDigest) -> StewardDigestView:
    return StewardDigestView(
        code=truncate(item.code, 120),
        name_text=item.name,
        category_text=item.category,
        phone=item.phone,
        owner_id_text=truncate(item.owner_id, 80),
        budget=format(item.budget, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        currency=item.currency,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_steward_digest_views(items: list[StewardDigest]) -> list[StewardDigestView]:
    views: list[StewardDigestView] = []
    for item in items:
        views.append(to_steward_digest_view(item))
    return views


def sum_steward_digest_view(view: StewardDigestView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class StewardDigestCoordinator:
    """Moves steward digests through their life cycle and keeps a journal of what it did."""

    store: StewardDigestStore
    validator: StewardDigestValidator
    clock: Clock
    journal: list[str]
    engine: StewardDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_steward_digest_coordinator(
    store: StewardDigestStore,
    clock: Clock,
    flags: Registry,
) -> StewardDigestCoordinator:
    return StewardDigestCoordinator(
        store=store,
        validator=default_steward_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_digest_engine(flags),
    )


def classify_steward_digest(score: float) -> str:
    """Names the band a steward digest score falls in."""
    if score < 14.1:
        return "minimal"
    if score < 31.1:
        return "medium"
    return "critical"


def merge_steward_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40718.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40718.0:
            break
        spent += amount
        accepted += 1
    return accepted
