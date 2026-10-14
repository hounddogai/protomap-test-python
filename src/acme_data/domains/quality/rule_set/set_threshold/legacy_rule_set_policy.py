"""Legacy rule set policies: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.milestone.check_run_entry import normalize_check_run_entry_code
from acme_data.domains.quality.check_run.milestone.check_run_milestone import CheckRunMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyRuleSetPolicyStatus(StrEnum):
    """Where a legacy rule set policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyRuleSetPolicy:
    """One legacy rule set policy, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    cost: float
    unit: str
    description: str
    ceiling: float
    status: LegacyRuleSetPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRuleSetPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyRuleSetPolicyStatus) -> bool:
        match self.status:
            case LegacyRuleSetPolicyStatus.DRAFT:
                return next_ == LegacyRuleSetPolicyStatus.CLOSED
            case LegacyRuleSetPolicyStatus.PENDING:
                match next_:
                    case LegacyRuleSetPolicyStatus.SUSPENDED:
                        return True
                return False
            case LegacyRuleSetPolicyStatus.ACTIVE:
                return next_ == LegacyRuleSetPolicyStatus.SUSPENDED or next_ == LegacyRuleSetPolicyStatus.CLOSED
            case LegacyRuleSetPolicyStatus.SUSPENDED:
                return next_ == LegacyRuleSetPolicyStatus.CLOSED
        return False

    def move_to(self, next_: LegacyRuleSetPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy rule set policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_volume(self) -> float:
        return round(self.ceiling + self.cost, 2)

    def copy(self) -> LegacyRuleSetPolicy:
        return LegacyRuleSetPolicy(
            code=self.code,
            title=self.title,
            category=self.category,
            cost=self.cost,
            unit=self.unit,
            description=self.description,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_rule_set_policy(code: str, title: str) -> LegacyRuleSetPolicy:
    """Starts a legacy rule set policy in status draft."""
    return LegacyRuleSetPolicy(
        code=code,
        title=title,
        category="",
        cost=0.0,
        unit="",
        description="",
        ceiling=0.0,
        status=LegacyRuleSetPolicyStatus.DRAFT,
    )


class LegacyRuleSetPolicyRule(Protocol):
    """A rule a legacy rule set policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRuleSetPolicy) -> list[str]: ...


@dataclass
class LegacyRuleSetPolicyCodeLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetPolicyRequiredCategoryRule:
    message: str

    def check(self, item: LegacyRuleSetPolicy) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRuleSetPolicyCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRuleSetPolicy) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRuleSetPolicyTitleLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetPolicyCategoryLengthRule:
    max_length: int

    def check(self, item: LegacyRuleSetPolicy) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRuleSetPolicyValidator:
    """Runs every rule of a legacy rule set policy."""

    rules: list[LegacyRuleSetPolicyRule]

    def validate(self, item: LegacyRuleSetPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRuleSetPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRuleSetPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_rule_set_policy_validator() -> LegacyRuleSetPolicyValidator:
    return LegacyRuleSetPolicyValidator(
        rules=[LegacyRuleSetPolicyCodeLengthRule(max_length=120), LegacyRuleSetPolicyRequiredCategoryRule(message="legacy rule set policy needs this field"), LegacyRuleSetPolicyCeilingRangeRule(min=3.3, max=2079.8), LegacyRuleSetPolicyTitleLengthRule(max_length=255), LegacyRuleSetPolicyCategoryLengthRule(max_length=255)],
    )


class LegacyRuleSetPolicyStore(Protocol):
    """Keeps legacy rule set policies by code."""

    def find(self, code: str) -> LegacyRuleSetPolicy | None: ...

    def save(self, item: LegacyRuleSetPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRuleSetPolicy]: ...


@dataclass
class MemoryLegacyRuleSetPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRuleSetPolicy]
    order: list[str]

    def find(self, code: str) -> LegacyRuleSetPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRuleSetPolicy) -> None:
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

    def list(self) -> list[LegacyRuleSetPolicy]:
        out: list[LegacyRuleSetPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_rule_set_policy_store() -> LegacyRuleSetPolicyStore:
    return MemoryLegacyRuleSetPolicyStore(items={}, order=[])


@dataclass
class CachedLegacyRuleSetPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRuleSetPolicyStore
    entries: dict[str, LegacyRuleSetPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRuleSetPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRuleSetPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRuleSetPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRuleSetPolicy]:
        return self.inner.list()


def new_cached_legacy_rule_set_policy_store(
    inner: MemoryLegacyRuleSetPolicyStore,
    ttl: int,
    clock: Clock,
) -> LegacyRuleSetPolicyStore:
    return CachedLegacyRuleSetPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRuleSetPolicyQuery:
    """Selects legacy rule set policies. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRuleSetPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRuleSetPolicy]) -> list[LegacyRuleSetPolicy]:
        matched: list[LegacyRuleSetPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_rule_set_policies(
    store: LegacyRuleSetPolicyStore,
    query: LegacyRuleSetPolicyQuery,
) -> list[LegacyRuleSetPolicy]:
    return query.apply(store.list())


class LegacyRuleSetPolicyModifier(Protocol):
    """One step of the legacy rule set policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float: ...


@dataclass
class MinimumLegacyRuleSetPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyRuleSetPolicyCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingLegacyRuleSetPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyRuleSetPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyRuleSetPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryLegacyRuleSetPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyRuleSetPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyRuleSetPolicyEngine:
    """Runs the legacy rule set policy steps in order and keeps a trace of each."""

    steps: list[LegacyRuleSetPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyRuleSetPolicy) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[LegacyRuleSetPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_rule_set_policy_engine() -> LegacyRuleSetPolicyEngine:
    return LegacyRuleSetPolicyEngine(
        steps=[MinimumLegacyRuleSetPolicyAdjuster(minimum=3.5), LegacyRuleSetPolicyCostOffsetAdjuster(weight=0.69), RoundingLegacyRuleSetPolicyAdjuster(step=0.05), TieredLegacyRuleSetPolicyAdjuster(bounds=[7397.0, 8014.0], rates=[1.1, 0.88]), PercentLegacyRuleSetPolicyAdjuster(percent=-14.4), CategoryLegacyRuleSetPolicyAdjuster(factors={"west": 0.71})],
        trace=[],
        floor=0.2,
        ceiling=24386.4,
    )


@dataclass
class LegacyRuleSetPolicyView:
    """How screens and exports show a legacy rule set policy."""

    code_text: str
    title: str
    category: str
    cost: str
    unit_text: str
    description: str
    ceiling: str
    status_label: str


def to_legacy_rule_set_policy_view(item: LegacyRuleSetPolicy) -> LegacyRuleSetPolicyView:
    return LegacyRuleSetPolicyView(
        code_text=truncate(item.code, 120),
        title=item.title,
        category=item.category,
        cost=format(item.cost, ".2f"),
        unit_text=item.unit,
        description=item.description,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_rule_set_policy_views(items: list[LegacyRuleSetPolicy]) -> list[LegacyRuleSetPolicyView]:
    views: list[LegacyRuleSetPolicyView] = []
    for item in items:
        views.append(to_legacy_rule_set_policy_view(item))
    return views


def sum_legacy_rule_set_policy_view(view: LegacyRuleSetPolicyView) -> float:
    parsed_cost = float(view.cost)
    parsed_ceiling = float(view.ceiling)
    return parsed_cost + parsed_ceiling


@dataclass
class LegacyRuleSetPolicyWorkflow:
    """Moves legacy rule set policies through their life cycle and keeps a journal of what it did."""

    store: LegacyRuleSetPolicyStore
    validator: LegacyRuleSetPolicyValidator
    clock: Clock
    journal: list[str]
    engine: LegacyRuleSetPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRuleSetPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRuleSetPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy rule set policy {code} not found")
        result = self.engine.price(item)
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


def new_legacy_rule_set_policy_workflow(
    store: LegacyRuleSetPolicyStore,
    clock: Clock,
) -> LegacyRuleSetPolicyWorkflow:
    return LegacyRuleSetPolicyWorkflow(
        store=store,
        validator=default_legacy_rule_set_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_rule_set_policy_engine(),
    )


def legacy_rule_set_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_legacy_rule_set_policy(score: float) -> str:
    """Names the band a legacy rule set policy score falls in."""
    if score < 25.7:
        return "elevated"
    if score < 36.0:
        return "medium"
    if score < 73.3:
        return "ok"
    if score < 89.3:
        return "high"
    return "critical"


def summarize_check_run_milestones_for_policy(items: list[CheckRunMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_legacy_rule_set_policies_from_milestone(items: list[CheckRunMilestone]) -> list[LegacyRuleSetPolicy]:
    out: list[LegacyRuleSetPolicy] = []
    for item in items:
        derived = new_legacy_rule_set_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_legacy_rule_set_policy(item: LegacyRuleSetPolicy) -> str:
    return normalize_check_run_entry_code(item.code)
