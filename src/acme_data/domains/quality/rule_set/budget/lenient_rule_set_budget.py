"""Lenient rule set budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_cycle.manual_profile_rule import classify_manual_profile_rule
from acme_data.domains.quality.profile.profile_cycle.regional_profile_cycle import RegionalProfileCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientRuleSetBudgetStatus(StrEnum):
    """Where a lenient rule set budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientRuleSetBudget:
    """A lenient rule set budget. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    locale: str
    weight: float
    window_days: int
    status: LenientRuleSetBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetBudgetStatus) -> bool:
        match self.status:
            case LenientRuleSetBudgetStatus.DRAFT:
                return next_ == LenientRuleSetBudgetStatus.PENDING or next_ == LenientRuleSetBudgetStatus.CLOSED
            case LenientRuleSetBudgetStatus.PENDING:
                match next_:
                    case LenientRuleSetBudgetStatus.SUSPENDED:
                        return True
                return False
            case LenientRuleSetBudgetStatus.ACTIVE:
                match next_:
                    case LenientRuleSetBudgetStatus.SUSPENDED | LenientRuleSetBudgetStatus.CLOSED:
                        return True
                return False
            case LenientRuleSetBudgetStatus.SUSPENDED:
                match next_:
                    case LenientRuleSetBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRuleSetBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.weight - float(self.window_days), 2)

    def copy(self) -> LenientRuleSetBudget:
        return LenientRuleSetBudget(
            code=self.code,
            label=self.label,
            archived=self.archived,
            locale=self.locale,
            weight=self.weight,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_rule_set_budget(code: str, label: str) -> LenientRuleSetBudget:
    """Starts a lenient rule set budget in status draft."""
    return LenientRuleSetBudget(
        code=code,
        label=label,
        archived=False,
        locale="",
        weight=0.0,
        window_days=0,
        status=LenientRuleSetBudgetStatus.DRAFT,
    )


class LenientRuleSetBudgetRule(Protocol):
    """A rule a lenient rule set budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientRuleSetBudget) -> list[str]: ...


@dataclass
class LenientRuleSetBudgetRequiredLabelRule:
    message: str

    def check(self, item: LenientRuleSetBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientRuleSetBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class LenientRuleSetBudgetRequiredLocaleRule:
    message: str

    def check(self, item: LenientRuleSetBudget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetBudgetArchivedGuardRule:
    limit: float

    def check(self, item: LenientRuleSetBudget) -> list[str]:
        if item.archived and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientRuleSetBudgetValidator:
    """Runs every rule of a lenient rule set budget."""

    rules: list[LenientRuleSetBudgetRule]

    def validate(self, item: LenientRuleSetBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRuleSetBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRuleSetBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rule_set_budget_validator() -> LenientRuleSetBudgetValidator:
    return LenientRuleSetBudgetValidator(
        rules=[LenientRuleSetBudgetRequiredLabelRule(message="lenient rule set budget needs this field"), LenientRuleSetBudgetAllowedLabelRule(allowed=["fallback", "primary", "rolling"]), LenientRuleSetBudgetRequiredLocaleRule(message="lenient rule set budget needs a value"), LenientRuleSetBudgetArchivedGuardRule(limit=3.4)],
    )


class LenientRuleSetBudgetStore(Protocol):
    """Keeps lenient rule set budgets by code."""

    def find(self, code: str) -> LenientRuleSetBudget | None: ...

    def save(self, item: LenientRuleSetBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRuleSetBudget]: ...


@dataclass
class MemoryLenientRuleSetBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRuleSetBudget]
    order: list[str]

    def find(self, code: str) -> LenientRuleSetBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRuleSetBudget) -> None:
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

    def list(self) -> list[LenientRuleSetBudget]:
        out: list[LenientRuleSetBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rule_set_budget_store() -> LenientRuleSetBudgetStore:
    return MemoryLenientRuleSetBudgetStore(items={}, order=[])


@dataclass
class CachedLenientRuleSetBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRuleSetBudgetStore
    entries: dict[str, LenientRuleSetBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRuleSetBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRuleSetBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRuleSetBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRuleSetBudget]:
        return self.inner.list()


def new_cached_lenient_rule_set_budget_store(
    inner: MemoryLenientRuleSetBudgetStore,
    ttl: int,
    clock: Clock,
) -> LenientRuleSetBudgetStore:
    return CachedLenientRuleSetBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRuleSetBudgetQuery:
    """Selects lenient rule set budgets. Empty fields match all."""

    locale: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRuleSetBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRuleSetBudget]) -> list[LenientRuleSetBudget]:
        matched: list[LenientRuleSetBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rule_set_budgets(
    store: LenientRuleSetBudgetStore,
    query: LenientRuleSetBudgetQuery,
) -> list[LenientRuleSetBudget]:
    return query.apply(store.list())


class LenientRuleSetBudgetStep(Protocol):
    """One step of the lenient rule set budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float: ...


@dataclass
class CapLenientRuleSetBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientRuleSetBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientRuleSetBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientRuleSetBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientRuleSetBudgetWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LenientRuleSetBudget, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class LenientRuleSetBudgetEngine:
    """Runs the lenient rule set budget steps in order and keeps a trace of each."""

    steps: list[LenientRuleSetBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientRuleSetBudget) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LenientRuleSetBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_rule_set_budget_engine() -> LenientRuleSetBudgetEngine:
    return LenientRuleSetBudgetEngine(
        steps=[CapLenientRuleSetBudgetAdjuster(cap=30878.0), MinimumLenientRuleSetBudgetAdjuster(minimum=32.6), TieredLenientRuleSetBudgetAdjuster(bounds=[7861.0, 8366.0, 9603.0], rates=[1.04, 1.05, 1.03]), RoundingLenientRuleSetBudgetAdjuster(step=0.1), LenientRuleSetBudgetWeightOffsetAdjuster(weight=0.65)],
        trace=[],
        floor=3.7,
        ceiling=81910.9,
    )


@dataclass
class LenientRuleSetBudgetView:
    """How screens and exports show a lenient rule set budget."""

    code: str
    label: str
    archived: str
    locale: str
    weight: str
    window_days_text: str
    status_label: str


def to_lenient_rule_set_budget_view(item: LenientRuleSetBudget) -> LenientRuleSetBudgetView:
    return LenientRuleSetBudgetView(
        code=item.code,
        label=item.label,
        archived=f"{item.archived}",
        locale=item.locale,
        weight=format(item.weight, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rule_set_budget_views(items: list[LenientRuleSetBudget]) -> list[LenientRuleSetBudgetView]:
    views: list[LenientRuleSetBudgetView] = []
    for item in items:
        views.append(to_lenient_rule_set_budget_view(item))
    return views


def sum_lenient_rule_set_budget_view(view: LenientRuleSetBudgetView) -> float:
    parsed_weight = float(view.weight)
    parsed_window_days = int(view.window_days_text)
    return parsed_weight + float(parsed_window_days)


@dataclass
class LenientRuleSetBudgetDesk:
    """Moves lenient rule set budgets through their life cycle and keeps a journal of what it did."""

    store: LenientRuleSetBudgetStore
    validator: LenientRuleSetBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LenientRuleSetBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rule set budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRuleSetBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rule set budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRuleSetBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rule set budget {code} not found")
        result = self.engine.compute(item)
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


def new_lenient_rule_set_budget_desk(store: LenientRuleSetBudgetStore, clock: Clock) -> LenientRuleSetBudgetDesk:
    return LenientRuleSetBudgetDesk(
        store=store,
        validator=default_lenient_rule_set_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_rule_set_budget_engine(),
    )


def lenient_rule_set_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85815.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85815.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_rule_set_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_profile_cycles_for_budget(items: list[RegionalProfileCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_rule_set_budgets_from_cycle(items: list[RegionalProfileCycle]) -> list[LenientRuleSetBudget]:
    out: list[LenientRuleSetBudget] = []
    for item in items:
        derived = new_lenient_rule_set_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_lenient_rule_set_budget(item: LenientRuleSetBudget) -> str:
    return classify_manual_profile_rule(item.adjusted_total())
