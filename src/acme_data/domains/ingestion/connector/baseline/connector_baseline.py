"""Connector baselines: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.metric.backfill_metric import BackfillMetric, backfill_metric_bucket
from acme_data.domains.ingestion.connector.mapping.weighted_connector_summary import (
    WeightedConnectorSummary,
    normalize_weighted_connector_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorBaselineStatus(StrEnum):
    """Where a connector baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorBaseline:
    """The record of a connector baseline and its current status."""

    code: str
    label: str
    maximum: float
    threshold: float
    description: str
    feature_name: str
    phone: str
    name: str
    summary: str
    status: ConnectorBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorBaselineStatus) -> bool:
        match self.status:
            case ConnectorBaselineStatus.NEW:
                return next_ == ConnectorBaselineStatus.RUNNING or next_ == ConnectorBaselineStatus.DONE
            case ConnectorBaselineStatus.QUEUED:
                match next_:
                    case ConnectorBaselineStatus.RUNNING | ConnectorBaselineStatus.FAILED:
                        return True
                return False
            case ConnectorBaselineStatus.RUNNING:
                match next_:
                    case ConnectorBaselineStatus.FAILED:
                        return True
                return False
            case ConnectorBaselineStatus.DONE:
                match next_:
                    case ConnectorBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(self.maximum * self.threshold, 2)

    def copy(self) -> ConnectorBaseline:
        return ConnectorBaseline(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            threshold=self.threshold,
            description=self.description,
            feature_name=self.feature_name,
            phone=self.phone,
            name=self.name,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_connector_baseline(code: str, label: str) -> ConnectorBaseline:
    """Starts a connector baseline in status new."""
    return ConnectorBaseline(
        code=code,
        label=label,
        maximum=0.0,
        threshold=0.0,
        description="",
        feature_name="",
        phone="",
        name="",
        summary="",
        status=ConnectorBaselineStatus.NEW,
    )


class ConnectorBaselineRule(Protocol):
    """A rule a connector baseline must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorBaseline) -> list[str]: ...


@dataclass
class ConnectorBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ConnectorBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBaselineDescriptionLengthRule:
    max_length: int

    def check(self, item: ConnectorBaseline) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorBaselineFeatureNameLengthRule:
    max_length: int

    def check(self, item: ConnectorBaseline) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBaselineRequiredCodeRule:
    message: str

    def check(self, item: ConnectorBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorBaselineValidator:
    """Runs every rule of a connector baseline."""

    rules: list[ConnectorBaselineRule]

    def validate(self, item: ConnectorBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_baseline_validator() -> ConnectorBaselineValidator:
    return ConnectorBaselineValidator(
        rules=[ConnectorBaselineCodeLengthRule(max_length=32), ConnectorBaselineLabelLengthRule(max_length=32), ConnectorBaselineDescriptionLengthRule(max_length=64), ConnectorBaselineCodePrefixRule(prefix="ACM"), ConnectorBaselineFeatureNameLengthRule(max_length=64), ConnectorBaselineRequiredCodeRule(message="connector baseline needs this field")],
    )


class ConnectorBaselineStore(Protocol):
    """Keeps connector baselines by code."""

    def find(self, code: str) -> ConnectorBaseline | None: ...

    def save(self, item: ConnectorBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorBaseline]: ...


@dataclass
class MemoryConnectorBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorBaseline]
    order: list[str]

    def find(self, code: str) -> ConnectorBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorBaseline) -> None:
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

    def list(self) -> list[ConnectorBaseline]:
        out: list[ConnectorBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_baseline_store() -> ConnectorBaselineStore:
    return MemoryConnectorBaselineStore(items={}, order=[])


@dataclass
class CachedConnectorBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorBaselineStore
    entries: dict[str, ConnectorBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorBaseline]:
        return self.inner.list()


def new_cached_connector_baseline_store(
    inner: MemoryConnectorBaselineStore,
    ttl: int,
    clock: Clock,
) -> ConnectorBaselineStore:
    return CachedConnectorBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorBaselineQuery:
    """Selects connector baselines. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorBaseline]) -> list[ConnectorBaseline]:
        matched: list[ConnectorBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_baselines(
    store: ConnectorBaselineStore,
    query: ConnectorBaselineQuery,
) -> list[ConnectorBaseline]:
    return query.apply(store.list())


class ConnectorBaselineStep(Protocol):
    """One step of the connector baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorBaseline, value: float) -> float: ...


@dataclass
class FlaggedConnectorBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorBaselineMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ConnectorBaseline, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class ConnectorBaselineEngine:
    """Runs the connector baseline steps in order and keeps a trace of each."""

    steps: list[ConnectorBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorBaseline) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ConnectorBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_baseline_engine(flags: Registry) -> ConnectorBaselineEngine:
    return ConnectorBaselineEngine(
        steps=[FlaggedConnectorBaselineAdjuster(flags=flags, flag="connector-baseline-legacy", percent=6.5), MinimumConnectorBaselineAdjuster(minimum=48.8), ConnectorBaselineMaximumOffsetAdjuster(weight=1.87)],
        trace=[],
        floor=1.0,
        ceiling=26437.7,
    )


@dataclass
class ConnectorBaselineReport:
    """Totals of connector baselines by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_connector_baseline_report(
    title: str,
    items: list[ConnectorBaseline],
    clock: Clock,
) -> ConnectorBaselineReport:
    groups: dict[str, list[ConnectorBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ConnectorBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorBaselineWorkflow:
    """Moves connector baselines through their life cycle and keeps a journal of what it did."""

    store: ConnectorBaselineStore
    validator: ConnectorBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector baseline {code} not found")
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


def new_connector_baseline_workflow(
    store: ConnectorBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ConnectorBaselineWorkflow:
    return ConnectorBaselineWorkflow(
        store=store,
        validator=default_connector_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_baseline_engine(flags),
    )


def connector_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22313.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22313.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_connector_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_connector_summaries_for_baseline(items: list[WeightedConnectorSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_connector_baselines_from_summary(items: list[WeightedConnectorSummary]) -> list[ConnectorBaseline]:
    out: list[ConnectorBaseline] = []
    for item in items:
        derived = new_connector_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_connector_baseline(item: ConnectorBaseline) -> str:
    return normalize_weighted_connector_summary_code(item.code)


def summarize_backfill_metrics_for_baseline(items: list[BackfillMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_connector_baselines_from_metric(items: list[BackfillMetric]) -> list[ConnectorBaseline]:
    out: list[ConnectorBaseline] = []
    for item in items:
        derived = new_connector_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_connector_baseline(item: ConnectorBaseline) -> str:
    return backfill_metric_bucket(item.effective_total())
