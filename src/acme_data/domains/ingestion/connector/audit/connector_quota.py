"""Connector quotas: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.milestone.sync_run_milestone import (
    SyncRunMilestone,
    sync_run_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorQuotaStatus(StrEnum):
    """Where a connector quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorQuota:
    """A connector quota as the connector team keeps it."""

    code: str
    title: str
    column: str
    partition: str
    channel: str
    quantity: int
    status: ConnectorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorQuotaStatus) -> bool:
        match self.status:
            case ConnectorQuotaStatus.NEW:
                return next_ == ConnectorQuotaStatus.FAILED
            case ConnectorQuotaStatus.QUEUED:
                match next_:
                    case ConnectorQuotaStatus.RUNNING | ConnectorQuotaStatus.DONE:
                        return True
                return False
            case ConnectorQuotaStatus.RUNNING:
                return next_ == ConnectorQuotaStatus.DONE or next_ == ConnectorQuotaStatus.FAILED
            case ConnectorQuotaStatus.DONE:
                match next_:
                    case ConnectorQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ConnectorQuota:
        return ConnectorQuota(
            code=self.code,
            title=self.title,
            column=self.column,
            partition=self.partition,
            channel=self.channel,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_connector_quota(code: str, title: str) -> ConnectorQuota:
    """Starts a connector quota in status new."""
    return ConnectorQuota(
        code=code,
        title=title,
        column="",
        partition="",
        channel="",
        quantity=0,
        status=ConnectorQuotaStatus.NEW,
    )


class ConnectorQuotaRule(Protocol):
    """A rule a connector quota must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorQuota) -> list[str]: ...


@dataclass
class ConnectorQuotaColumnLengthRule:
    max_length: int

    def check(self, item: ConnectorQuota) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorQuotaAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ConnectorQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is not allowed"]
        return []


@dataclass
class ConnectorQuotaPartitionLengthRule:
    max_length: int

    def check(self, item: ConnectorQuota) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorQuotaRequiredPartitionRule:
    message: str

    def check(self, item: ConnectorQuota) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorQuotaRequiredCodeRule:
    message: str

    def check(self, item: ConnectorQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorQuotaValidator:
    """Runs every rule of a connector quota."""

    rules: list[ConnectorQuotaRule]

    def validate(self, item: ConnectorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_quota_validator() -> ConnectorQuotaValidator:
    return ConnectorQuotaValidator(
        rules=[ConnectorQuotaColumnLengthRule(max_length=86400), ConnectorQuotaAllowedColumnRule(allowed=[]), ConnectorQuotaPartitionLengthRule(max_length=1000), ConnectorQuotaRequiredPartitionRule(message="connector quota needs this field"), ConnectorQuotaRequiredCodeRule(message="connector quota needs an entry")],
    )


class ConnectorQuotaStore(Protocol):
    """Keeps connector quotas by code."""

    def find(self, code: str) -> ConnectorQuota | None: ...

    def save(self, item: ConnectorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorQuota]: ...


@dataclass
class MemoryConnectorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorQuota]
    order: list[str]

    def find(self, code: str) -> ConnectorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorQuota) -> None:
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

    def list(self) -> list[ConnectorQuota]:
        out: list[ConnectorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_quota_store() -> ConnectorQuotaStore:
    return MemoryConnectorQuotaStore(items={}, order=[])


@dataclass
class CachedConnectorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorQuotaStore
    entries: dict[str, ConnectorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorQuota]:
        return self.inner.list()


def new_cached_connector_quota_store(
    inner: MemoryConnectorQuotaStore,
    ttl: int,
    clock: Clock,
) -> ConnectorQuotaStore:
    return CachedConnectorQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorQuotaQuery:
    """Selects connector quotas. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorQuota]) -> list[ConnectorQuota]:
        matched: list[ConnectorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_quotas(store: ConnectorQuotaStore, query: ConnectorQuotaQuery) -> list[ConnectorQuota]:
    return query.apply(store.list())


class ConnectorQuotaAdjuster(Protocol):
    """One step of the connector quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorQuota, value: float) -> float: ...


@dataclass
class ConnectorQuotaQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ConnectorQuota, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredConnectorQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumConnectorQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConnectorQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorQuotaEngine:
    """Runs the connector quota steps in order and keeps a trace of each."""

    steps: list[ConnectorQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorQuota) -> float:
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

    def evaluate_all(self, items: list[ConnectorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_quota_engine() -> ConnectorQuotaEngine:
    return ConnectorQuotaEngine(
        steps=[ConnectorQuotaQuantityOffsetAdjuster(weight=1.79), TieredConnectorQuotaAdjuster(bounds=[1280.0, 4878.0, 8706.0, 9685.0], rates=[0.87, 1.15, 1.16, 1.02]), MinimumConnectorQuotaAdjuster(minimum=42.8), PercentConnectorQuotaAdjuster(percent=-5.0), RoundingConnectorQuotaAdjuster(step=5.0)],
        trace=[],
        floor=4.0,
        ceiling=88072.3,
    )


@dataclass
class ConnectorQuotaView:
    """How screens and exports show a connector quota."""

    code: str
    title_text: str
    column: str
    partition: str
    channel: str
    quantity: str
    status_label: str


def to_connector_quota_view(item: ConnectorQuota) -> ConnectorQuotaView:
    return ConnectorQuotaView(
        code=item.code,
        title_text=item.title,
        column=item.column,
        partition=truncate(item.partition, 64),
        channel=item.channel,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_connector_quota_views(items: list[ConnectorQuota]) -> list[ConnectorQuotaView]:
    views: list[ConnectorQuotaView] = []
    for item in items:
        views.append(to_connector_quota_view(item))
    return views


def sum_connector_quota_view(view: ConnectorQuotaView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class ConnectorQuotaReport:
    """Totals of connector quotas by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_connector_quota_report(title: str, items: list[ConnectorQuota], clock: Clock) -> ConnectorQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorQuotaManager:
    """Moves connector quotas through their life cycle and keeps a journal of what it did."""

    store: ConnectorQuotaStore
    validator: ConnectorQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector quota {code} not found")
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


def new_connector_quota_manager(store: ConnectorQuotaStore, clock: Clock) -> ConnectorQuotaManager:
    return ConnectorQuotaManager(
        store=store,
        validator=default_connector_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_quota_engine(),
    )


def connector_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def connector_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_connector_quota_code(code: str) -> str:
    """Puts a connector quota code in its canonical CQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQ-"):
        return clean
    return f"CQ-{clean.replace(' ', '-')}"


def connector_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19197.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19197.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_sync_run_milestones_for_quota(items: list[SyncRunMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_connector_quotas_from_milestone(items: list[SyncRunMilestone]) -> list[ConnectorQuota]:
    out: list[ConnectorQuota] = []
    for item in items:
        derived = new_connector_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_connector_quota(item: ConnectorQuota) -> str:
    return sync_run_milestone_bucket(item.measured_value())
