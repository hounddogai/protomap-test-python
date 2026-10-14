"""Regional consent budgets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalConsentBudgetStatus(StrEnum):
    """Where a regional consent budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalConsentBudget:
    """The record of a regional consent budget and its current status."""

    code: str
    title: str
    amount: float
    reviewer: str
    archived: bool
    approved: bool
    owner_team: str
    feature_name: str
    status: RegionalConsentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentBudgetStatus) -> bool:
        match self.status:
            case RegionalConsentBudgetStatus.REQUESTED:
                return next_ == RegionalConsentBudgetStatus.EXPIRED
            case RegionalConsentBudgetStatus.GRANTED:
                return next_ == RegionalConsentBudgetStatus.REVOKED
            case RegionalConsentBudgetStatus.REVOKED:
                return next_ == RegionalConsentBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalConsentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> RegionalConsentBudget:
        return RegionalConsentBudget(
            code=self.code,
            title=self.title,
            amount=self.amount,
            reviewer=self.reviewer,
            archived=self.archived,
            approved=self.approved,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_consent_budget(code: str, title: str) -> RegionalConsentBudget:
    """Starts a regional consent budget in status requested."""
    return RegionalConsentBudget(
        code=code,
        title=title,
        amount=0.0,
        reviewer="",
        archived=False,
        approved=False,
        owner_team="",
        feature_name="",
        status=RegionalConsentBudgetStatus.REQUESTED,
    )


class RegionalConsentBudgetRule(Protocol):
    """A rule a regional consent budget must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentBudget) -> list[str]: ...


@dataclass
class RegionalConsentBudgetRequiredOwnerTeamRule:
    message: str

    def check(self, item: RegionalConsentBudget) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentBudgetTitleLengthRule:
    max_length: int

    def check(self, item: RegionalConsentBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentBudgetCodePrefixRule:
    prefix: str

    def check(self, item: RegionalConsentBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalConsentBudgetArchivedGuardRule:
    limit: float

    def check(self, item: RegionalConsentBudget) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalConsentBudgetValidator:
    """Runs every rule of a regional consent budget."""

    rules: list[RegionalConsentBudgetRule]

    def validate(self, item: RegionalConsentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_budget_validator() -> RegionalConsentBudgetValidator:
    return RegionalConsentBudgetValidator(
        rules=[RegionalConsentBudgetRequiredOwnerTeamRule(message="regional consent budget needs a value"), RegionalConsentBudgetTitleLengthRule(max_length=32), RegionalConsentBudgetCodePrefixRule(prefix="X"), RegionalConsentBudgetArchivedGuardRule(limit=4.9)],
    )


class RegionalConsentBudgetStore(Protocol):
    """Keeps regional consent budgets by code."""

    def find(self, code: str) -> RegionalConsentBudget | None: ...

    def save(self, item: RegionalConsentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentBudget]: ...


@dataclass
class MemoryRegionalConsentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentBudget]
    order: list[str]

    def find(self, code: str) -> RegionalConsentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentBudget) -> None:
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

    def list(self) -> list[RegionalConsentBudget]:
        out: list[RegionalConsentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_budget_store() -> RegionalConsentBudgetStore:
    return MemoryRegionalConsentBudgetStore(items={}, order=[])


@dataclass
class CachedRegionalConsentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentBudgetStore
    entries: dict[str, RegionalConsentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentBudget]:
        return self.inner.list()


def new_cached_regional_consent_budget_store(
    inner: MemoryRegionalConsentBudgetStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentBudgetStore:
    return CachedRegionalConsentBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentBudgetQuery:
    """Selects regional consent budgets. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentBudget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentBudget]) -> list[RegionalConsentBudget]:
        matched: list[RegionalConsentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_budgets(
    store: RegionalConsentBudgetStore,
    query: RegionalConsentBudgetQuery,
) -> list[RegionalConsentBudget]:
    return query.apply(store.list())


class RegionalConsentBudgetStep(Protocol):
    """One step of the regional consent budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentBudget, value: float) -> float: ...


@dataclass
class TieredRegionalConsentBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalConsentBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamRegionalConsentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalConsentBudgetAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class FlaggedRegionalConsentBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalConsentBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalConsentBudgetEngine:
    """Runs the regional consent budget steps in order and keeps a trace of each."""

    steps: list[RegionalConsentBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalConsentBudget) -> float:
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

    def evaluate_all(self, items: list[RegionalConsentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_consent_budget_engine(flags: Registry) -> RegionalConsentBudgetEngine:
    return RegionalConsentBudgetEngine(
        steps=[TieredRegionalConsentBudgetAdjuster(bounds=[4092.0, 5167.0], rates=[0.87, 0.86]), PercentRegionalConsentBudgetAdjuster(percent=24.1), OwnerTeamRegionalConsentBudgetAdjuster(factors={"east": 0.93}), RegionalConsentBudgetAmountOffsetAdjuster(weight=1.97), FlaggedRegionalConsentBudgetAdjuster(flags=flags, flag="regional-consent-budget-capped", percent=8.5), RoundingRegionalConsentBudgetAdjuster(step=1.0)],
        trace=[],
        floor=4.1,
        ceiling=14178.1,
    )


@dataclass
class RegionalConsentBudgetCoordinator:
    """Moves regional consent budgets through their life cycle and keeps a journal of what it did."""

    store: RegionalConsentBudgetStore
    validator: RegionalConsentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConsentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsentBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsentBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_consent_budget_coordinator(
    store: RegionalConsentBudgetStore,
    clock: Clock,
    flags: Registry,
) -> RegionalConsentBudgetCoordinator:
    return RegionalConsentBudgetCoordinator(
        store=store,
        validator=default_regional_consent_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_consent_budget_engine(flags),
    )


def regional_consent_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89204.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89204.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_consent_budget_code(code: str) -> str:
    """Puts a regional consent budget code in its canonical RCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCB-"):
        return clean
    return f"RCB-{clean.replace(' ', '-')}"


def merge_regional_consent_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_consent_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
