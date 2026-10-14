"""Batched warehouse credit exceptions: the record, its validation rules, stores, calculation, views, reports,
workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedWarehouseCreditExceptionStatus(StrEnum):
    """Where a batched warehouse credit exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedWarehouseCreditException:
    """The record of a batched warehouse credit exception and its current status."""

    code: str
    name: str
    description: str
    limit: int
    accuracy: float
    minimum: float
    discount: float
    channel: str
    margin: float
    cost: float
    partition: str
    status: BatchedWarehouseCreditExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedWarehouseCreditExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedWarehouseCreditExceptionStatus) -> bool:
        match self.status:
            case BatchedWarehouseCreditExceptionStatus.REQUESTED:
                return next_ == BatchedWarehouseCreditExceptionStatus.EXPIRED
            case BatchedWarehouseCreditExceptionStatus.GRANTED:
                match next_:
                    case BatchedWarehouseCreditExceptionStatus.REVOKED | BatchedWarehouseCreditExceptionStatus.EXPIRED:
                        return True
                return False
            case BatchedWarehouseCreditExceptionStatus.REVOKED:
                return next_ == BatchedWarehouseCreditExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedWarehouseCreditExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched warehouse credit exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(self.cost - self.accuracy, 2)

    def copy(self) -> BatchedWarehouseCreditException:
        return BatchedWarehouseCreditException(
            code=self.code,
            name=self.name,
            description=self.description,
            limit=self.limit,
            accuracy=self.accuracy,
            minimum=self.minimum,
            discount=self.discount,
            channel=self.channel,
            margin=self.margin,
            cost=self.cost,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_warehouse_credit_exception(code: str, name: str) -> BatchedWarehouseCreditException:
    """Starts a batched warehouse credit exception in status requested."""
    return BatchedWarehouseCreditException(
        code=code,
        name=name,
        description="",
        limit=0,
        accuracy=0.0,
        minimum=0.0,
        discount=0.0,
        channel="",
        margin=0.0,
        cost=0.0,
        partition="",
        status=BatchedWarehouseCreditExceptionStatus.REQUESTED,
    )


class BatchedWarehouseCreditExceptionRule(Protocol):
    """A rule a batched warehouse credit exception must pass. Check returns its problems, or none."""

    def check(self, item: BatchedWarehouseCreditException) -> list[str]: ...


@dataclass
class BatchedWarehouseCreditExceptionAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedWarehouseCreditException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class BatchedWarehouseCreditExceptionCodeLengthRule:
    max_length: int

    def check(self, item: BatchedWarehouseCreditException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedWarehouseCreditExceptionCodePrefixRule:
    prefix: str

    def check(self, item: BatchedWarehouseCreditException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedWarehouseCreditExceptionLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedWarehouseCreditException) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedWarehouseCreditExceptionRequiredChannelRule:
    message: str

    def check(self, item: BatchedWarehouseCreditException) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedWarehouseCreditExceptionValidator:
    """Runs every rule of a batched warehouse credit exception."""

    rules: list[BatchedWarehouseCreditExceptionRule]

    def validate(self, item: BatchedWarehouseCreditException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedWarehouseCreditException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedWarehouseCreditException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_warehouse_credit_exception_validator() -> BatchedWarehouseCreditExceptionValidator:
    return BatchedWarehouseCreditExceptionValidator(
        rules=[BatchedWarehouseCreditExceptionAllowedNameRule(allowed=[]), BatchedWarehouseCreditExceptionCodeLengthRule(max_length=86400), BatchedWarehouseCreditExceptionCodePrefixRule(prefix="X"), BatchedWarehouseCreditExceptionLimitRangeRule(min=3600, max=86400), BatchedWarehouseCreditExceptionRequiredChannelRule(message="batched warehouse credit exception needs a value")],
    )


class BatchedWarehouseCreditExceptionStore(Protocol):
    """Keeps batched warehouse credit exceptions by code."""

    def find(self, code: str) -> BatchedWarehouseCreditException | None: ...

    def save(self, item: BatchedWarehouseCreditException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedWarehouseCreditException]: ...


@dataclass
class MemoryBatchedWarehouseCreditExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedWarehouseCreditException]
    order: list[str]

    def find(self, code: str) -> BatchedWarehouseCreditException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedWarehouseCreditException) -> None:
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

    def list(self) -> list[BatchedWarehouseCreditException]:
        out: list[BatchedWarehouseCreditException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_warehouse_credit_exception_store() -> BatchedWarehouseCreditExceptionStore:
    return MemoryBatchedWarehouseCreditExceptionStore(items={}, order=[])


@dataclass
class CachedBatchedWarehouseCreditExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedWarehouseCreditExceptionStore
    entries: dict[str, BatchedWarehouseCreditException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedWarehouseCreditException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedWarehouseCreditException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedWarehouseCreditException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedWarehouseCreditException]:
        return self.inner.list()


def new_cached_batched_warehouse_credit_exception_store(
    inner: MemoryBatchedWarehouseCreditExceptionStore,
    ttl: int,
    clock: Clock,
) -> BatchedWarehouseCreditExceptionStore:
    return CachedBatchedWarehouseCreditExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedWarehouseCreditExceptionQuery:
    """Selects batched warehouse credit exceptions. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedWarehouseCreditException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedWarehouseCreditException]) -> list[BatchedWarehouseCreditException]:
        matched: list[BatchedWarehouseCreditException] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_warehouse_credit_exceptions(
    store: BatchedWarehouseCreditExceptionStore,
    query: BatchedWarehouseCreditExceptionQuery,
) -> list[BatchedWarehouseCreditException]:
    return query.apply(store.list())


class BatchedWarehouseCreditExceptionFactor(Protocol):
    """One step of the batched warehouse credit exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float: ...


@dataclass
class PercentBatchedWarehouseCreditExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedWarehouseCreditExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedWarehouseCreditExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedWarehouseCreditExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelBatchedWarehouseCreditExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedWarehouseCreditException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedWarehouseCreditExceptionEngine:
    """Runs the batched warehouse credit exception steps in order and keeps a trace of each."""

    steps: list[BatchedWarehouseCreditExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedWarehouseCreditException) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BatchedWarehouseCreditException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_warehouse_credit_exception_engine() -> BatchedWarehouseCreditExceptionEngine:
    return BatchedWarehouseCreditExceptionEngine(
        steps=[PercentBatchedWarehouseCreditExceptionAdjuster(percent=-10.2), CapBatchedWarehouseCreditExceptionAdjuster(cap=23119.0), RoundingBatchedWarehouseCreditExceptionAdjuster(step=0.05), TieredBatchedWarehouseCreditExceptionAdjuster(bounds=[7224.0, 8277.0, 8540.0, 9351.0], rates=[1.06, 0.82, 0.88, 1.05]), ChannelBatchedWarehouseCreditExceptionAdjuster(factors={"south": 1.16, "online": 1.2})],
        trace=[],
        floor=1.5,
        ceiling=30687.2,
    )


@dataclass
class BatchedWarehouseCreditExceptionView:
    """How screens and exports show a batched warehouse credit exception."""

    code: str
    name: str
    description: str
    limit: str
    accuracy_text: str
    minimum: str
    discount: str
    channel_text: str
    margin: str
    cost: str
    partition: str
    status_label: str


def to_batched_warehouse_credit_exception_view(
    item: BatchedWarehouseCreditException,
) -> BatchedWarehouseCreditExceptionView:
    return BatchedWarehouseCreditExceptionView(
        code=truncate(item.code, 64),
        name=item.name,
        description=item.description,
        limit=str(item.limit),
        accuracy_text=format(item.accuracy, ".2f"),
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        channel_text=item.channel,
        margin=format(item.margin, ".2f"),
        cost=format(item.cost, ".2f"),
        partition=truncate(item.partition, 80),
        status_label=f"{item.status}".upper(),
    )


def to_batched_warehouse_credit_exception_views(
    items: list[BatchedWarehouseCreditException],
) -> list[BatchedWarehouseCreditExceptionView]:
    views: list[BatchedWarehouseCreditExceptionView] = []
    for item in items:
        views.append(to_batched_warehouse_credit_exception_view(item))
    return views


def sum_batched_warehouse_credit_exception_view(view: BatchedWarehouseCreditExceptionView) -> float:
    parsed_limit = int(view.limit)
    parsed_accuracy = float(view.accuracy_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_limit) + parsed_accuracy + parsed_minimum


@dataclass
class BatchedWarehouseCreditExceptionReport:
    """Totals of batched warehouse credit exceptions by channel."""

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


def build_batched_warehouse_credit_exception_report(
    title: str,
    items: list[BatchedWarehouseCreditException],
    clock: Clock,
) -> BatchedWarehouseCreditExceptionReport:
    groups: dict[str, list[BatchedWarehouseCreditException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedWarehouseCreditException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedWarehouseCreditExceptionReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


@dataclass
class BatchedWarehouseCreditExceptionWorkflow:
    """Moves batched warehouse credit exceptions through their life cycle and keeps a journal of what it did."""

    store: BatchedWarehouseCreditExceptionStore
    validator: BatchedWarehouseCreditExceptionValidator
    clock: Clock
    journal: list[str]
    engine: BatchedWarehouseCreditExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedWarehouseCreditExceptionStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedWarehouseCreditExceptionStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit exception {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_batched_warehouse_credit_exception_workflow(
    store: BatchedWarehouseCreditExceptionStore,
    clock: Clock,
) -> BatchedWarehouseCreditExceptionWorkflow:
    return BatchedWarehouseCreditExceptionWorkflow(
        store=store,
        validator=default_batched_warehouse_credit_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_warehouse_credit_exception_engine(),
    )


def normalize_batched_warehouse_credit_exception_code(code: str) -> str:
    """Puts a batched warehouse credit exception code in its canonical BWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BWCE-"):
        return clean
    return f"BWCE-{clean.replace(' ', '-')}"


def batched_warehouse_credit_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87785.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87785.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_warehouse_credit_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_warehouse_credit_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-warehouse-credit-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
