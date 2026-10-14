"""Batched deployment rules: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.template.evaluation_metric import EvaluationMetric, evaluation_metric_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedDeploymentRuleStatus(StrEnum):
    """Where a batched deployment rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedDeploymentRule:
    """One batched deployment rule, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    updated_at: int
    source: str
    status: BatchedDeploymentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeploymentRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeploymentRuleStatus) -> bool:
        match self.status:
            case BatchedDeploymentRuleStatus.CREATED:
                match next_:
                    case BatchedDeploymentRuleStatus.VALIDATED:
                        return True
                return False
            case BatchedDeploymentRuleStatus.VALIDATED:
                return next_ == BatchedDeploymentRuleStatus.RETIRED
            case BatchedDeploymentRuleStatus.PUBLISHED:
                match next_:
                    case BatchedDeploymentRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDeploymentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched deployment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.ratio * float(self.updated_at), 2)

    def copy(self) -> BatchedDeploymentRule:
        return BatchedDeploymentRule(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            updated_at=self.updated_at,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_deployment_rule(code: str, label: str) -> BatchedDeploymentRule:
    """Starts a batched deployment rule in status created."""
    return BatchedDeploymentRule(
        code=code,
        label=label,
        ratio=0.0,
        updated_at=0,
        source="",
        status=BatchedDeploymentRuleStatus.CREATED,
    )


class BatchedDeploymentRuleRule(Protocol):
    """A rule a batched deployment rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeploymentRule) -> list[str]: ...


@dataclass
class BatchedDeploymentRuleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDeploymentRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDeploymentRuleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentRuleSourceLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentRule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentRuleRequiredLabelRule:
    message: str

    def check(self, item: BatchedDeploymentRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentRuleValidator:
    """Runs every rule of a batched deployment rule."""

    rules: list[BatchedDeploymentRuleRule]

    def validate(self, item: BatchedDeploymentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeploymentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeploymentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_deployment_rule_validator() -> BatchedDeploymentRuleValidator:
    return BatchedDeploymentRuleValidator(
        rules=[BatchedDeploymentRuleCodePrefixRule(prefix="ACM"), BatchedDeploymentRuleLabelLengthRule(max_length=120), BatchedDeploymentRuleSourceLengthRule(max_length=86400), BatchedDeploymentRuleRequiredLabelRule(message="batched deployment rule needs a value")],
    )


class BatchedDeploymentRuleStore(Protocol):
    """Keeps batched deployment rules by code."""

    def find(self, code: str) -> BatchedDeploymentRule | None: ...

    def save(self, item: BatchedDeploymentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeploymentRule]: ...


@dataclass
class MemoryBatchedDeploymentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeploymentRule]
    order: list[str]

    def find(self, code: str) -> BatchedDeploymentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeploymentRule) -> None:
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

    def list(self) -> list[BatchedDeploymentRule]:
        out: list[BatchedDeploymentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_deployment_rule_store() -> BatchedDeploymentRuleStore:
    return MemoryBatchedDeploymentRuleStore(items={}, order=[])


@dataclass
class CachedBatchedDeploymentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeploymentRuleStore
    entries: dict[str, BatchedDeploymentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeploymentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeploymentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeploymentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeploymentRule]:
        return self.inner.list()


def new_cached_batched_deployment_rule_store(
    inner: MemoryBatchedDeploymentRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeploymentRuleStore:
    return CachedBatchedDeploymentRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeploymentRuleQuery:
    """Selects batched deployment rules. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeploymentRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeploymentRule]) -> list[BatchedDeploymentRule]:
        matched: list[BatchedDeploymentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_deployment_rules(
    store: BatchedDeploymentRuleStore,
    query: BatchedDeploymentRuleQuery,
) -> list[BatchedDeploymentRule]:
    return query.apply(store.list())


class BatchedDeploymentRuleAdjuster(Protocol):
    """One step of the batched deployment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDeploymentRule, value: float) -> float: ...


@dataclass
class SourceBatchedDeploymentRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: BatchedDeploymentRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedDeploymentRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDeploymentRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedDeploymentRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDeploymentRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedDeploymentRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDeploymentRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedDeploymentRuleEngine:
    """Runs the batched deployment rule steps in order and keeps a trace of each."""

    steps: list[BatchedDeploymentRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedDeploymentRule) -> float:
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

    def evaluate_all(self, items: list[BatchedDeploymentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_deployment_rule_engine() -> BatchedDeploymentRuleEngine:
    return BatchedDeploymentRuleEngine(
        steps=[SourceBatchedDeploymentRuleAdjuster(factors={"retail": 1.28}), TieredBatchedDeploymentRuleAdjuster(bounds=[2356.0, 6736.0, 7715.0, 9448.0], rates=[0.9, 1.06, 0.85, 0.95]), PercentBatchedDeploymentRuleAdjuster(percent=20.1), RoundingBatchedDeploymentRuleAdjuster(step=0.05)],
        trace=[],
        floor=1.9,
        ceiling=7805.7,
    )


@dataclass
class BatchedDeploymentRuleView:
    """How screens and exports show a batched deployment rule."""

    code_text: str
    label: str
    ratio_text: str
    updated_at: str
    source: str
    status_label: str


def to_batched_deployment_rule_view(item: BatchedDeploymentRule) -> BatchedDeploymentRuleView:
    return BatchedDeploymentRuleView(
        code_text=truncate(item.code, 80),
        label=item.label,
        ratio_text=format(item.ratio, ".2f"),
        updated_at=str(item.updated_at),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_batched_deployment_rule_views(items: list[BatchedDeploymentRule]) -> list[BatchedDeploymentRuleView]:
    views: list[BatchedDeploymentRuleView] = []
    for item in items:
        views.append(to_batched_deployment_rule_view(item))
    return views


def sum_batched_deployment_rule_view(view: BatchedDeploymentRuleView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_ratio + float(parsed_updated_at)


@dataclass
class BatchedDeploymentRuleReport:
    """Totals of batched deployment rules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_batched_deployment_rule_report(
    title: str,
    items: list[BatchedDeploymentRule],
    clock: Clock,
) -> BatchedDeploymentRuleReport:
    groups: dict[str, list[BatchedDeploymentRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedDeploymentRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return BatchedDeploymentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedDeploymentRuleWorkflow:
    """Moves batched deployment rules through their life cycle and keeps a journal of what it did."""

    store: BatchedDeploymentRuleStore
    validator: BatchedDeploymentRuleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedDeploymentRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDeploymentRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDeploymentRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_deployment_rule_workflow(
    store: BatchedDeploymentRuleStore,
    clock: Clock,
) -> BatchedDeploymentRuleWorkflow:
    return BatchedDeploymentRuleWorkflow(
        store=store,
        validator=default_batched_deployment_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_deployment_rule_engine(),
    )


def batched_deployment_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def batched_deployment_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85103.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85103.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_deployment_rule_code(code: str) -> str:
    """Puts a batched deployment rule code in its canonical BDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDR-"):
        return clean
    return f"BDR-{clean.replace(' ', '-')}"


def summarize_evaluation_metrics_for_rule(items: list[EvaluationMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_batched_deployment_rules_from_metric(items: list[EvaluationMetric]) -> list[BatchedDeploymentRule]:
    out: list[BatchedDeploymentRule] = []
    for item in items:
        derived = new_batched_deployment_rule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_batched_deployment_rule(item: BatchedDeploymentRule) -> str:
    return evaluation_metric_bucket(item.projected_load())
