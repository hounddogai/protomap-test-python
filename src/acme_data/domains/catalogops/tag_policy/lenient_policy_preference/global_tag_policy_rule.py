"""Global tag policy rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalTagPolicyRuleStatus(StrEnum):
    """Where a global tag policy rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTagPolicyRule:
    """A global tag policy rule. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    active: bool
    cost: float
    category: str
    status: GlobalTagPolicyRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyRuleStatus) -> bool:
        match self.status:
            case GlobalTagPolicyRuleStatus.NEW:
                return next_ == GlobalTagPolicyRuleStatus.QUEUED
            case GlobalTagPolicyRuleStatus.QUEUED:
                match next_:
                    case GlobalTagPolicyRuleStatus.RUNNING | GlobalTagPolicyRuleStatus.DONE:
                        return True
                return False
            case GlobalTagPolicyRuleStatus.RUNNING:
                return next_ == GlobalTagPolicyRuleStatus.FAILED
            case GlobalTagPolicyRuleStatus.DONE:
                return next_ == GlobalTagPolicyRuleStatus.FAILED
        return False

    def move_to(self, next_: GlobalTagPolicyRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global tag policy rule'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> GlobalTagPolicyRule:
        return GlobalTagPolicyRule(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            active=self.active,
            cost=self.cost,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_tag_policy_rule(code: str, label: str) -> GlobalTagPolicyRule:
    """Starts a global tag policy rule in status new."""
    return GlobalTagPolicyRule(
        code=code,
        label=label,
        owner_id="",
        active=False,
        cost=0.0,
        category="",
        status=GlobalTagPolicyRuleStatus.NEW,
    )


class GlobalTagPolicyRuleRule(Protocol):
    """A rule a global tag policy rule must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyRule) -> list[str]: ...


@dataclass
class GlobalTagPolicyRuleRequiredCategoryRule:
    message: str

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyRuleCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTagPolicyRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class GlobalTagPolicyRuleCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTagPolicyRuleAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is too long"]
        return []


@dataclass
class GlobalTagPolicyRuleLabelLengthRule:
    max_length: int

    def check(self, item: GlobalTagPolicyRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTagPolicyRuleValidator:
    """Runs every rule of a global tag policy rule."""

    rules: list[GlobalTagPolicyRuleRule]

    def validate(self, item: GlobalTagPolicyRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTagPolicyRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_rule_validator() -> GlobalTagPolicyRuleValidator:
    return GlobalTagPolicyRuleValidator(
        rules=[GlobalTagPolicyRuleRequiredCategoryRule(message="global tag policy rule needs an entry"), GlobalTagPolicyRuleCodePrefixRule(prefix="ACM"), GlobalTagPolicyRuleCostRangeRule(min=1.5, max=2916.4), GlobalTagPolicyRuleCategoryLengthRule(max_length=3600), GlobalTagPolicyRuleAllowedCategoryRule(allowed=[]), GlobalTagPolicyRuleLabelLengthRule(max_length=1000)],
    )


class GlobalTagPolicyRuleStore(Protocol):
    """Keeps global tag policy rules by code."""

    def find(self, code: str) -> GlobalTagPolicyRule | None: ...

    def save(self, item: GlobalTagPolicyRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTagPolicyRule]: ...


@dataclass
class MemoryGlobalTagPolicyRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTagPolicyRule]
    order: list[str]

    def find(self, code: str) -> GlobalTagPolicyRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTagPolicyRule) -> None:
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

    def list(self) -> list[GlobalTagPolicyRule]:
        out: list[GlobalTagPolicyRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_tag_policy_rule_store() -> GlobalTagPolicyRuleStore:
    return MemoryGlobalTagPolicyRuleStore(items={}, order=[])


@dataclass
class CachedGlobalTagPolicyRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTagPolicyRuleStore
    entries: dict[str, GlobalTagPolicyRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTagPolicyRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTagPolicyRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTagPolicyRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTagPolicyRule]:
        return self.inner.list()


def new_cached_global_tag_policy_rule_store(
    inner: MemoryGlobalTagPolicyRuleStore,
    ttl: int,
    clock: Clock,
) -> GlobalTagPolicyRuleStore:
    return CachedGlobalTagPolicyRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTagPolicyRuleQuery:
    """Selects global tag policy rules. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTagPolicyRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTagPolicyRule]) -> list[GlobalTagPolicyRule]:
        matched: list[GlobalTagPolicyRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_tag_policy_rules(
    store: GlobalTagPolicyRuleStore,
    query: GlobalTagPolicyRuleQuery,
) -> list[GlobalTagPolicyRule]:
    return query.apply(store.list())


class GlobalTagPolicyRuleFactor(Protocol):
    """One step of the global tag policy rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTagPolicyRule, value: float) -> float: ...


@dataclass
class FlaggedGlobalTagPolicyRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalTagPolicyRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryGlobalTagPolicyRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalTagPolicyRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalTagPolicyRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalTagPolicyRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalTagPolicyRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTagPolicyRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalTagPolicyRuleEngine:
    """Runs the global tag policy rule steps in order and keeps a trace of each."""

    steps: list[GlobalTagPolicyRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalTagPolicyRule) -> float:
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

    def evaluate_all(self, items: list[GlobalTagPolicyRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_tag_policy_rule_engine(flags: Registry) -> GlobalTagPolicyRuleEngine:
    return GlobalTagPolicyRuleEngine(
        steps=[FlaggedGlobalTagPolicyRuleAdjuster(flags=flags, flag="global-tag-policy-rule-primary", percent=-9.2), CategoryGlobalTagPolicyRuleAdjuster(factors={"east": 1.05, "central": 0.7, "north": 0.91}), TieredGlobalTagPolicyRuleAdjuster(bounds=[3430.0, 7049.0], rates=[0.9, 1.18]), RoundingGlobalTagPolicyRuleAdjuster(step=0.1)],
        trace=[],
        floor=3.3,
        ceiling=49564.7,
    )


@dataclass
class GlobalTagPolicyRuleView:
    """How screens and exports show a global tag policy rule."""

    code: str
    label: str
    owner_id_text: str
    active_text: str
    cost: str
    category: str
    status_label: str


def to_global_tag_policy_rule_view(item: GlobalTagPolicyRule) -> GlobalTagPolicyRuleView:
    return GlobalTagPolicyRuleView(
        code=truncate(item.code, 120),
        label=item.label,
        owner_id_text=item.owner_id,
        active_text=f"{item.active}",
        cost=format(item.cost, ".2f"),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_global_tag_policy_rule_views(items: list[GlobalTagPolicyRule]) -> list[GlobalTagPolicyRuleView]:
    views: list[GlobalTagPolicyRuleView] = []
    for item in items:
        views.append(to_global_tag_policy_rule_view(item))
    return views


def sum_global_tag_policy_rule_view(view: GlobalTagPolicyRuleView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class GlobalTagPolicyRuleReport:
    """Totals of global tag policy rules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_tag_policy_rule_report(
    title: str,
    items: list[GlobalTagPolicyRule],
    clock: Clock,
) -> GlobalTagPolicyRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalTagPolicyRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalTagPolicyRuleWorkflow:
    """Moves global tag policy rules through their life cycle and keeps a journal of what it did."""

    store: GlobalTagPolicyRuleStore
    validator: GlobalTagPolicyRuleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTagPolicyRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTagPolicyRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTagPolicyRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy rule {code} not found")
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


def new_global_tag_policy_rule_workflow(
    store: GlobalTagPolicyRuleStore,
    clock: Clock,
    flags: Registry,
) -> GlobalTagPolicyRuleWorkflow:
    return GlobalTagPolicyRuleWorkflow(
        store=store,
        validator=default_global_tag_policy_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_global_tag_policy_rule_engine(flags),
    )


def normalize_global_tag_policy_rule_code(code: str) -> str:
    """Puts a global tag policy rule code in its canonical GTPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTPR-"):
        return clean
    return f"GTPR-{clean.replace(' ', '-')}"


def global_tag_policy_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def global_tag_policy_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_tag_policy_rule(score: float) -> str:
    """Names the band a global tag policy rule score falls in."""
    if score < 1.4:
        return "low"
    if score < 38.0:
        return "elevated"
    if score < 43.3:
        return "critical"
    if score < 73.6:
        return "watch"
    return "high"
