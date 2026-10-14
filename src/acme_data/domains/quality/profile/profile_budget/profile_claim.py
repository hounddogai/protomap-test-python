"""Profile claims: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ProfileClaimStatus(StrEnum):
    """Where a profile claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileClaim:
    """One profile claim, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    revision: int
    region: str
    contact_email: str
    budget: float
    quantity: int
    description: str
    sample_rate: float
    timezone: str
    status: ProfileClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileClaimStatus) -> bool:
        match self.status:
            case ProfileClaimStatus.DRAFT:
                return next_ == ProfileClaimStatus.SUSPENDED
            case ProfileClaimStatus.PENDING:
                match next_:
                    case ProfileClaimStatus.ACTIVE:
                        return True
                return False
            case ProfileClaimStatus.ACTIVE:
                match next_:
                    case ProfileClaimStatus.SUSPENDED | ProfileClaimStatus.CLOSED:
                        return True
                return False
            case ProfileClaimStatus.SUSPENDED:
                return next_ == ProfileClaimStatus.CLOSED
        return False

    def move_to(self, next_: ProfileClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.quantity) * self.budget, 2)

    def copy(self) -> ProfileClaim:
        return ProfileClaim(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            revision=self.revision,
            region=self.region,
            contact_email=self.contact_email,
            budget=self.budget,
            quantity=self.quantity,
            description=self.description,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_profile_claim(code: str, label: str) -> ProfileClaim:
    """Starts a profile claim in status draft."""
    return ProfileClaim(
        code=code,
        label=label,
        threshold=0.0,
        revision=0,
        region="",
        contact_email="",
        budget=0.0,
        quantity=0,
        description="",
        sample_rate=0.0,
        timezone="",
        status=ProfileClaimStatus.DRAFT,
    )


class ProfileClaimRule(Protocol):
    """A rule a profile claim must pass. Check returns its problems, or none."""

    def check(self, item: ProfileClaim) -> list[str]: ...


@dataclass
class ProfileClaimLabelLengthRule:
    max_length: int

    def check(self, item: ProfileClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileClaimBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ProfileClaim) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ProfileClaimCodeLengthRule:
    max_length: int

    def check(self, item: ProfileClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileClaimRequiredLabelRule:
    message: str

    def check(self, item: ProfileClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileClaimRequiredRegionRule:
    message: str

    def check(self, item: ProfileClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileClaimValidator:
    """Runs every rule of a profile claim."""

    rules: list[ProfileClaimRule]

    def validate(self, item: ProfileClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_claim_validator() -> ProfileClaimValidator:
    return ProfileClaimValidator(
        rules=[ProfileClaimLabelLengthRule(max_length=64), ProfileClaimBudgetRangeRule(min=1.6, max=2647.4), ProfileClaimCodeLengthRule(max_length=64), ProfileClaimRequiredLabelRule(message="profile claim needs this field"), ProfileClaimRequiredRegionRule(message="profile claim needs an entry")],
    )


class ProfileClaimStore(Protocol):
    """Keeps profile claims by code."""

    def find(self, code: str) -> ProfileClaim | None: ...

    def save(self, item: ProfileClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileClaim]: ...


@dataclass
class MemoryProfileClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileClaim]
    order: list[str]

    def find(self, code: str) -> ProfileClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileClaim) -> None:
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

    def list(self) -> list[ProfileClaim]:
        out: list[ProfileClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_claim_store() -> ProfileClaimStore:
    return MemoryProfileClaimStore(items={}, order=[])


@dataclass
class CachedProfileClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileClaimStore
    entries: dict[str, ProfileClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileClaim]:
        return self.inner.list()


def new_cached_profile_claim_store(inner: MemoryProfileClaimStore, ttl: int, clock: Clock) -> ProfileClaimStore:
    return CachedProfileClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileClaimQuery:
    """Selects profile claims. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileClaim]) -> list[ProfileClaim]:
        matched: list[ProfileClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_claims(store: ProfileClaimStore, query: ProfileClaimQuery) -> list[ProfileClaim]:
    return query.apply(store.list())


class ProfileClaimStep(Protocol):
    """One step of the profile claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileClaim, value: float) -> float: ...


@dataclass
class RoundingProfileClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumProfileClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentProfileClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredProfileClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedProfileClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfileClaimQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ProfileClaim, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class ProfileClaimEngine:
    """Runs the profile claim steps in order and keeps a trace of each."""

    steps: list[ProfileClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileClaim) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ProfileClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_claim_engine(flags: Registry) -> ProfileClaimEngine:
    return ProfileClaimEngine(
        steps=[RoundingProfileClaimAdjuster(step=0.25), MinimumProfileClaimAdjuster(minimum=33.6), PercentProfileClaimAdjuster(percent=21.8), TieredProfileClaimAdjuster(bounds=[5530.0, 6085.0, 6514.0, 9865.0], rates=[0.84, 0.97, 1.19, 1.2]), FlaggedProfileClaimAdjuster(flags=flags, flag="profile-claim-legacy", percent=6.0), ProfileClaimQuantityOffsetAdjuster(weight=1.18)],
        trace=[],
        floor=1.3,
        ceiling=92956.5,
    )


@dataclass
class ProfileClaimView:
    """How screens and exports show a profile claim."""

    code_text: str
    label: str
    threshold: str
    revision: str
    region: str
    contact_email: str
    budget: str
    quantity_text: str
    description: str
    sample_rate: str
    timezone: str
    status_label: str


def to_profile_claim_view(item: ProfileClaim) -> ProfileClaimView:
    return ProfileClaimView(
        code_text=item.code,
        label=truncate(item.label, 120),
        threshold=format(item.threshold, ".2f"),
        revision=str(item.revision),
        region=item.region,
        contact_email=item.contact_email,
        budget=format(item.budget, ".2f"),
        quantity_text=str(item.quantity),
        description=truncate(item.description, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_profile_claim_views(items: list[ProfileClaim]) -> list[ProfileClaimView]:
    views: list[ProfileClaimView] = []
    for item in items:
        views.append(to_profile_claim_view(item))
    return views


def sum_profile_claim_view(view: ProfileClaimView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_revision = int(view.revision)
    parsed_budget = float(view.budget)
    return parsed_threshold + float(parsed_revision) + parsed_budget


@dataclass
class ProfileClaimWorkflow:
    """Moves profile claims through their life cycle and keeps a journal of what it did."""

    store: ProfileClaimStore
    validator: ProfileClaimValidator
    clock: Clock
    journal: list[str]
    engine: ProfileClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile claim {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_profile_claim_workflow(store: ProfileClaimStore, clock: Clock, flags: Registry) -> ProfileClaimWorkflow:
    return ProfileClaimWorkflow(
        store=store,
        validator=default_profile_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_claim_engine(flags),
    )


def profile_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26448.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26448.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_profile_claim(score: float) -> str:
    """Names the band a profile claim score falls in."""
    if score < 18.4:
        return "ok"
    if score < 52.9:
        return "elevated"
    if score < 75.0:
        return "critical"
    return "watch"
