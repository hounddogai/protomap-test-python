"""Domain entries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DomainEntryStatus(StrEnum):
    """Where a domain entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DomainEntry:
    """A domain entry as the domain team keeps it."""

    code: str
    title: str
    discount: float
    feature_name: str
    ends_at: int
    amount: float
    owner_team: str
    budget: float
    timezone: str
    status: DomainEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DomainEntryStatus) -> bool:
        match self.status:
            case DomainEntryStatus.REQUESTED:
                return next_ == DomainEntryStatus.REVOKED or next_ == DomainEntryStatus.EXPIRED
            case DomainEntryStatus.GRANTED:
                return next_ == DomainEntryStatus.REVOKED
            case DomainEntryStatus.REVOKED:
                match next_:
                    case DomainEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'domain entry'} {self.code}"

    def effective_load(self) -> float:
        return round(self.budget + self.discount, 2)

    def copy(self) -> DomainEntry:
        return DomainEntry(
            code=self.code,
            title=self.title,
            discount=self.discount,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            amount=self.amount,
            owner_team=self.owner_team,
            budget=self.budget,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_domain_entry(code: str, title: str) -> DomainEntry:
    """Starts a domain entry in status requested."""
    return DomainEntry(
        code=code,
        title=title,
        discount=0.0,
        feature_name="",
        ends_at=0,
        amount=0.0,
        owner_team="",
        budget=0.0,
        timezone="",
        status=DomainEntryStatus.REQUESTED,
    )


class DomainEntryRule(Protocol):
    """A rule a domain entry must pass. Check returns its problems, or none."""

    def check(self, item: DomainEntry) -> list[str]: ...


@dataclass
class DomainEntryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DomainEntry) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainEntryFeatureNameLengthRule:
    max_length: int

    def check(self, item: DomainEntry) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainEntryRequiredTitleRule:
    message: str

    def check(self, item: DomainEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainEntryAmountRangeRule:
    min: float
    max: float

    def check(self, item: DomainEntry) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class DomainEntryTitleLengthRule:
    max_length: int

    def check(self, item: DomainEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainEntryRequiredFeatureNameRule:
    message: str

    def check(self, item: DomainEntry) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainEntryValidator:
    """Runs every rule of a domain entry."""

    rules: list[DomainEntryRule]

    def validate(self, item: DomainEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_entry_validator() -> DomainEntryValidator:
    return DomainEntryValidator(
        rules=[DomainEntryDiscountRangeRule(min=6.1, max=4978.0), DomainEntryFeatureNameLengthRule(max_length=3600), DomainEntryRequiredTitleRule(message="domain entry needs this field"), DomainEntryAmountRangeRule(min=3.5, max=3502.5), DomainEntryTitleLengthRule(max_length=86400), DomainEntryRequiredFeatureNameRule(message="domain entry needs this field")],
    )


class DomainEntryStore(Protocol):
    """Keeps domain entries by code."""

    def find(self, code: str) -> DomainEntry | None: ...

    def save(self, item: DomainEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainEntry]: ...


@dataclass
class MemoryDomainEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainEntry]
    order: list[str]

    def find(self, code: str) -> DomainEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainEntry) -> None:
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

    def list(self) -> list[DomainEntry]:
        out: list[DomainEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_entry_store() -> DomainEntryStore:
    return MemoryDomainEntryStore(items={}, order=[])


@dataclass
class CachedDomainEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainEntryStore
    entries: dict[str, DomainEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainEntry]:
        return self.inner.list()


def new_cached_domain_entry_store(inner: MemoryDomainEntryStore, ttl: int, clock: Clock) -> DomainEntryStore:
    return CachedDomainEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainEntryQuery:
    """Selects domain entries. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainEntry) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainEntry]) -> list[DomainEntry]:
        matched: list[DomainEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_entries(store: DomainEntryStore, query: DomainEntryQuery) -> list[DomainEntry]:
    return query.apply(store.list())


class DomainEntryStep(Protocol):
    """One step of the domain entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainEntry, value: float) -> float: ...


@dataclass
class OwnerTeamDomainEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DomainEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDomainEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDomainEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainEntryBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: DomainEntry, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumDomainEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainEntryEngine:
    """Runs the domain entry steps in order and keeps a trace of each."""

    steps: list[DomainEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DomainEntry) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_domain_entry_engine() -> DomainEntryEngine:
    return DomainEntryEngine(
        steps=[OwnerTeamDomainEntryAdjuster(factors={"central": 0.97, "retail": 0.79}), RoundingDomainEntryAdjuster(step=0.05), PercentDomainEntryAdjuster(percent=2.3), TieredDomainEntryAdjuster(bounds=[8495.0, 9306.0], rates=[1.2, 1.05]), DomainEntryBudgetOffsetAdjuster(weight=1.58), MinimumDomainEntryAdjuster(minimum=15.1)],
        trace=[],
        floor=0.7,
        ceiling=51018.2,
    )


@dataclass
class DomainEntryView:
    """How screens and exports show a domain entry."""

    code: str
    title: str
    discount: str
    feature_name_text: str
    ends_at: str
    amount: str
    owner_team_text: str
    budget_text: str
    timezone: str
    status_label: str


def to_domain_entry_view(item: DomainEntry) -> DomainEntryView:
    return DomainEntryView(
        code=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        feature_name_text=truncate(item.feature_name, 64),
        ends_at=str(item.ends_at),
        amount=format(item.amount, ".2f"),
        owner_team_text=item.owner_team,
        budget_text=format(item.budget, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_domain_entry_views(items: list[DomainEntry]) -> list[DomainEntryView]:
    views: list[DomainEntryView] = []
    for item in items:
        views.append(to_domain_entry_view(item))
    return views


def sum_domain_entry_view(view: DomainEntryView) -> float:
    parsed_discount = float(view.discount)
    parsed_ends_at = int(view.ends_at)
    parsed_amount = float(view.amount)
    return parsed_discount + float(parsed_ends_at) + parsed_amount


def domain_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_domain_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74430.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74430.0:
            break
        spent += amount
        accepted += 1
    return accepted
