"""Rule set metrics: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.rollup.expectation_rollup import classify_expectation_rollup
from acme_data.domains.quality.expectation.rollup.strict_expectation_score import StrictExpectationScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RuleSetMetricStatus(StrEnum):
    """Where a rule set metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetMetric:
    """One rule set metric, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    name: str
    attempts: int
    drift: float
    limit: int
    null_ratio: float
    discount: float
    dataset_id: str
    status: RuleSetMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetMetricStatus) -> bool:
        match self.status:
            case RuleSetMetricStatus.PROPOSED:
                return next_ == RuleSetMetricStatus.REJECTED
            case RuleSetMetricStatus.APPROVED:
                return next_ == RuleSetMetricStatus.REJECTED
            case RuleSetMetricStatus.REJECTED:
                return next_ == RuleSetMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: RuleSetMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rule set metric'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.discount + self.null_ratio, 2)

    def copy(self) -> RuleSetMetric:
        return RuleSetMetric(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            name=self.name,
            attempts=self.attempts,
            drift=self.drift,
            limit=self.limit,
            null_ratio=self.null_ratio,
            discount=self.discount,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_metric(code: str, label: str) -> RuleSetMetric:
    """Starts a rule set metric in status proposed."""
    return RuleSetMetric(
        code=code,
        label=label,
        accuracy=0.0,
        name="",
        attempts=0,
        drift=0.0,
        limit=0,
        null_ratio=0.0,
        discount=0.0,
        dataset_id="",
        status=RuleSetMetricStatus.PROPOSED,
    )


class RuleSetMetricRule(Protocol):
    """A rule a rule set metric must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetMetric) -> list[str]: ...


@dataclass
class RuleSetMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RuleSetMetricDriftRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetMetric) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetMetricRequiredNameRule:
    message: str

    def check(self, item: RuleSetMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetMetricRequiredDatasetIdRule:
    message: str

    def check(self, item: RuleSetMetric) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetMetricValidator:
    """Runs every rule of a rule set metric."""

    rules: list[RuleSetMetricRule]

    def validate(self, item: RuleSetMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_metric_validator() -> RuleSetMetricValidator:
    return RuleSetMetricValidator(
        rules=[RuleSetMetricLimitRangeRule(min=16, max=64), RuleSetMetricDriftRangeRule(min=0.5, max=4540.9), RuleSetMetricRequiredNameRule(message="rule set metric needs this field"), RuleSetMetricRequiredDatasetIdRule(message="rule set metric needs an entry")],
    )


class RuleSetMetricStore(Protocol):
    """Keeps rule set metrics by code."""

    def find(self, code: str) -> RuleSetMetric | None: ...

    def save(self, item: RuleSetMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetMetric]: ...


@dataclass
class MemoryRuleSetMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetMetric]
    order: list[str]

    def find(self, code: str) -> RuleSetMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetMetric) -> None:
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

    def list(self) -> list[RuleSetMetric]:
        out: list[RuleSetMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_metric_store() -> RuleSetMetricStore:
    return MemoryRuleSetMetricStore(items={}, order=[])


@dataclass
class CachedRuleSetMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetMetricStore
    entries: dict[str, RuleSetMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetMetric]:
        return self.inner.list()


def new_cached_rule_set_metric_store(inner: MemoryRuleSetMetricStore, ttl: int, clock: Clock) -> RuleSetMetricStore:
    return CachedRuleSetMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetMetricQuery:
    """Selects rule set metrics. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetMetric]) -> list[RuleSetMetric]:
        matched: list[RuleSetMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_metrics(store: RuleSetMetricStore, query: RuleSetMetricQuery) -> list[RuleSetMetric]:
    return query.apply(store.list())


@dataclass
class RuleSetMetricWorkflow:
    """Moves rule set metrics through their life cycle and keeps a journal of what it did."""

    store: RuleSetMetricStore
    validator: RuleSetMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rule_set_metric_workflow(store: RuleSetMetricStore, clock: Clock) -> RuleSetMetricWorkflow:
    return RuleSetMetricWorkflow(
        store=store,
        validator=default_rule_set_metric_validator(),
        clock=clock,
        journal=[],
    )


def rule_set_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48181.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48181.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rule_set_metric(score: float) -> str:
    """Names the band a rule set metric score falls in."""
    if score < 2.3:
        return "low"
    if score < 61.3:
        return "watch"
    return "minimal"


def summarize_strict_expectation_scores_for_metric(items: list[StrictExpectationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_rule_set_metrics_from_score(items: list[StrictExpectationScore]) -> list[RuleSetMetric]:
    out: list[RuleSetMetric] = []
    for item in items:
        derived = new_rule_set_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_rule_set_metric(item: RuleSetMetric) -> str:
    return classify_expectation_rollup(item.effective_volume())
