"""Rule set batches: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.budget.profile_budget import classify_profile_budget
from acme_data.domains.quality.profile.budget.profile_proposal import ProfileProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RuleSetBatchStatus(StrEnum):
    """Where a rule set batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetBatch:
    """One rule set batch, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    budget: float
    title: str
    minimum: float
    freshness_hours: int
    sample_rate: float
    starts_at: int
    owner_id: str
    status: RuleSetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetBatchStatus) -> bool:
        match self.status:
            case RuleSetBatchStatus.PROPOSED:
                return next_ == RuleSetBatchStatus.APPROVED or next_ == RuleSetBatchStatus.REJECTED
            case RuleSetBatchStatus.APPROVED:
                return next_ == RuleSetBatchStatus.REJECTED or next_ == RuleSetBatchStatus.WITHDRAWN
            case RuleSetBatchStatus.REJECTED:
                return next_ == RuleSetBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: RuleSetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rule set batch'} {self.code}"

    def projected_load(self) -> float:
        return round(self.drift - float(self.starts_at), 2)

    def copy(self) -> RuleSetBatch:
        return RuleSetBatch(
            code=self.code,
            label=self.label,
            drift=self.drift,
            budget=self.budget,
            title=self.title,
            minimum=self.minimum,
            freshness_hours=self.freshness_hours,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_batch(code: str, label: str) -> RuleSetBatch:
    """Starts a rule set batch in status proposed."""
    return RuleSetBatch(
        code=code,
        label=label,
        drift=0.0,
        budget=0.0,
        title="",
        minimum=0.0,
        freshness_hours=0,
        sample_rate=0.0,
        starts_at=0,
        owner_id="",
        status=RuleSetBatchStatus.PROPOSED,
    )


class RuleSetBatchRule(Protocol):
    """A rule a rule set batch must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetBatch) -> list[str]: ...


@dataclass
class RuleSetBatchFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetBatch) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetBatchRequiredCodeRule:
    message: str

    def check(self, item: RuleSetBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetBatchTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBatchCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetBatchOwnerIdLengthRule:
    max_length: int

    def check(self, item: RuleSetBatch) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBatchBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetBatch) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetBatchValidator:
    """Runs every rule of a rule set batch."""

    rules: list[RuleSetBatchRule]

    def validate(self, item: RuleSetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_batch_validator() -> RuleSetBatchValidator:
    return RuleSetBatchValidator(
        rules=[RuleSetBatchFreshnessHoursRangeRule(min=32, max=255), RuleSetBatchRequiredCodeRule(message="rule set batch needs an entry"), RuleSetBatchTitleLengthRule(max_length=16), RuleSetBatchCodePrefixRule(prefix="OPS"), RuleSetBatchOwnerIdLengthRule(max_length=1000), RuleSetBatchBudgetRangeRule(min=6.2, max=4710.0)],
    )


class RuleSetBatchStore(Protocol):
    """Keeps rule set batches by code."""

    def find(self, code: str) -> RuleSetBatch | None: ...

    def save(self, item: RuleSetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetBatch]: ...


@dataclass
class MemoryRuleSetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetBatch]
    order: list[str]

    def find(self, code: str) -> RuleSetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetBatch) -> None:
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

    def list(self) -> list[RuleSetBatch]:
        out: list[RuleSetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_batch_store() -> RuleSetBatchStore:
    return MemoryRuleSetBatchStore(items={}, order=[])


@dataclass
class CachedRuleSetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetBatchStore
    entries: dict[str, RuleSetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetBatch]:
        return self.inner.list()


def new_cached_rule_set_batch_store(inner: MemoryRuleSetBatchStore, ttl: int, clock: Clock) -> RuleSetBatchStore:
    return CachedRuleSetBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetBatchQuery:
    """Selects rule set batches. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetBatch]) -> list[RuleSetBatch]:
        matched: list[RuleSetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_batches(store: RuleSetBatchStore, query: RuleSetBatchQuery) -> list[RuleSetBatch]:
    return query.apply(store.list())


class RuleSetBatchModifier(Protocol):
    """One step of the rule set batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetBatch, value: float) -> float: ...


@dataclass
class LabelRuleSetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RuleSetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRuleSetBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRuleSetBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetBatchEngine:
    """Runs the rule set batch steps in order and keeps a trace of each."""

    steps: list[RuleSetBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetBatch) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[RuleSetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_batch_engine() -> RuleSetBatchEngine:
    return RuleSetBatchEngine(
        steps=[LabelRuleSetBatchAdjuster(factors={"north": 0.93, "online": 1.37}), CapRuleSetBatchAdjuster(cap=48035.0), TieredRuleSetBatchAdjuster(bounds=[2576.0, 3890.0, 5411.0, 5741.0], rates=[0.86, 0.88, 0.87, 0.97])],
        trace=[],
        floor=2.1,
        ceiling=93528.1,
    )


@dataclass
class RuleSetBatchView:
    """How screens and exports show a rule set batch."""

    code_text: str
    label_text: str
    drift: str
    budget: str
    title_text: str
    minimum_text: str
    freshness_hours_text: str
    sample_rate: str
    starts_at: str
    owner_id: str
    status_label: str


def to_rule_set_batch_view(item: RuleSetBatch) -> RuleSetBatchView:
    return RuleSetBatchView(
        code_text=item.code,
        label_text=item.label,
        drift=format(item.drift, ".2f"),
        budget=format(item.budget, ".2f"),
        title_text=item.title,
        minimum_text=format(item.minimum, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        sample_rate=format(item.sample_rate, ".2f"),
        starts_at=str(item.starts_at),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_batch_views(items: list[RuleSetBatch]) -> list[RuleSetBatchView]:
    views: list[RuleSetBatchView] = []
    for item in items:
        views.append(to_rule_set_batch_view(item))
    return views


def sum_rule_set_batch_view(view: RuleSetBatchView) -> float:
    parsed_drift = float(view.drift)
    parsed_budget = float(view.budget)
    parsed_minimum = float(view.minimum_text)
    return parsed_drift + parsed_budget + parsed_minimum


@dataclass
class RuleSetBatchDesk:
    """Moves rule set batches through their life cycle and keeps a journal of what it did."""

    store: RuleSetBatchStore
    validator: RuleSetBatchValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set batch {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rule_set_batch_desk(store: RuleSetBatchStore, clock: Clock) -> RuleSetBatchDesk:
    return RuleSetBatchDesk(
        store=store,
        validator=default_rule_set_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_batch_engine(),
    )


def rule_set_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rule_set_batch(score: float) -> str:
    """Names the band a rule set batch score falls in."""
    if score < 17.0:
        return "elevated"
    if score < 71.3:
        return "low"
    return "high"


def rule_set_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_rule_set_batch_code(code: str) -> str:
    """Puts a rule set batch code in its canonical RSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSB-"):
        return clean
    return f"RSB-{clean.replace(' ', '-')}"


def summarize_profile_proposals_for_batch(items: list[ProfileProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_rule_set_batches_from_proposal(items: list[ProfileProposal]) -> list[RuleSetBatch]:
    out: list[RuleSetBatch] = []
    for item in items:
        derived = new_rule_set_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_rule_set_batch(item: RuleSetBatch) -> str:
    return classify_profile_budget(item.projected_load())
