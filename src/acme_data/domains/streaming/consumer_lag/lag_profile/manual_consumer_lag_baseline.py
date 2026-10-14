"""Manual consumer lag baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualConsumerLagBaselineStatus(StrEnum):
    """Where a manual consumer lag baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualConsumerLagBaseline:
    """One manual consumer lag baseline, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    schema_version: int
    priority: int
    channel: str
    status: ManualConsumerLagBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagBaselineStatus) -> bool:
        match self.status:
            case ManualConsumerLagBaselineStatus.DRAFT:
                return next_ == ManualConsumerLagBaselineStatus.SUSPENDED
            case ManualConsumerLagBaselineStatus.PENDING:
                match next_:
                    case ManualConsumerLagBaselineStatus.CLOSED:
                        return True
                return False
            case ManualConsumerLagBaselineStatus.ACTIVE:
                match next_:
                    case ManualConsumerLagBaselineStatus.SUSPENDED | ManualConsumerLagBaselineStatus.CLOSED:
                        return True
                return False
            case ManualConsumerLagBaselineStatus.SUSPENDED:
                match next_:
                    case ManualConsumerLagBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsumerLagBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.priority) * float(self.schema_version), 2)

    def copy(self) -> ManualConsumerLagBaseline:
        return ManualConsumerLagBaseline(
            code=self.code,
            name=self.name,
            description=self.description,
            schema_version=self.schema_version,
            priority=self.priority,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_consumer_lag_baseline(code: str, name: str) -> ManualConsumerLagBaseline:
    """Starts a manual consumer lag baseline in status draft."""
    return ManualConsumerLagBaseline(
        code=code,
        name=name,
        description="",
        schema_version=0,
        priority=0,
        channel="",
        status=ManualConsumerLagBaselineStatus.DRAFT,
    )


class ManualConsumerLagBaselineRule(Protocol):
    """A rule a manual consumer lag baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagBaseline) -> list[str]: ...


@dataclass
class ManualConsumerLagBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsumerLagBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsumerLagBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagBaselineNameLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagBaselineRequiredChannelRule:
    message: str

    def check(self, item: ManualConsumerLagBaseline) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagBaselineAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ManualConsumerLagBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is duplicated"]
        return []


@dataclass
class ManualConsumerLagBaselineValidator:
    """Runs every rule of a manual consumer lag baseline."""

    rules: list[ManualConsumerLagBaselineRule]

    def validate(self, item: ManualConsumerLagBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsumerLagBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_baseline_validator() -> ManualConsumerLagBaselineValidator:
    return ManualConsumerLagBaselineValidator(
        rules=[ManualConsumerLagBaselineCodePrefixRule(prefix="OPS"), ManualConsumerLagBaselineCodeLengthRule(max_length=16), ManualConsumerLagBaselineNameLengthRule(max_length=86400), ManualConsumerLagBaselineRequiredChannelRule(message="manual consumer lag baseline needs this field"), ManualConsumerLagBaselineAllowedDescriptionRule(allowed=[])],
    )


class ManualConsumerLagBaselineStore(Protocol):
    """Keeps manual consumer lag baselines by code."""

    def find(self, code: str) -> ManualConsumerLagBaseline | None: ...

    def save(self, item: ManualConsumerLagBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagBaseline]: ...


@dataclass
class MemoryManualConsumerLagBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagBaseline]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagBaseline) -> None:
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

    def list(self) -> list[ManualConsumerLagBaseline]:
        out: list[ManualConsumerLagBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_baseline_store() -> ManualConsumerLagBaselineStore:
    return MemoryManualConsumerLagBaselineStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagBaselineStore
    entries: dict[str, ManualConsumerLagBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagBaseline]:
        return self.inner.list()


def new_cached_manual_consumer_lag_baseline_store(
    inner: MemoryManualConsumerLagBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagBaselineStore:
    return CachedManualConsumerLagBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagBaselineQuery:
    """Selects manual consumer lag baselines. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagBaseline]) -> list[ManualConsumerLagBaseline]:
        matched: list[ManualConsumerLagBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_baselines(
    store: ManualConsumerLagBaselineStore,
    query: ManualConsumerLagBaselineQuery,
) -> list[ManualConsumerLagBaseline]:
    return query.apply(store.list())


class ManualConsumerLagBaselineAdjuster(Protocol):
    """One step of the manual consumer lag baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsumerLagBaseline, value: float) -> float: ...


@dataclass
class CapManualConsumerLagBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualConsumerLagBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualConsumerLagBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConsumerLagBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualConsumerLagBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualConsumerLagBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualConsumerLagBaselineEngine:
    """Runs the manual consumer lag baseline steps in order and keeps a trace of each."""

    steps: list[ManualConsumerLagBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualConsumerLagBaseline) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ManualConsumerLagBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_consumer_lag_baseline_engine() -> ManualConsumerLagBaselineEngine:
    return ManualConsumerLagBaselineEngine(
        steps=[CapManualConsumerLagBaselineAdjuster(cap=16507.0), TieredManualConsumerLagBaselineAdjuster(bounds=[6321.0, 8917.0], rates=[1.18, 1.19]), MinimumManualConsumerLagBaselineAdjuster(minimum=45.4)],
        trace=[],
        floor=2.9,
        ceiling=19430.8,
    )


@dataclass
class ManualConsumerLagBaselineView:
    """How screens and exports show a manual consumer lag baseline."""

    code_text: str
    name: str
    description: str
    schema_version: str
    priority: str
    channel: str
    status_label: str


def to_manual_consumer_lag_baseline_view(item: ManualConsumerLagBaseline) -> ManualConsumerLagBaselineView:
    return ManualConsumerLagBaselineView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 120),
        description=item.description,
        schema_version=str(item.schema_version),
        priority=str(item.priority),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_manual_consumer_lag_baseline_views(
    items: list[ManualConsumerLagBaseline],
) -> list[ManualConsumerLagBaselineView]:
    views: list[ManualConsumerLagBaselineView] = []
    for item in items:
        views.append(to_manual_consumer_lag_baseline_view(item))
    return views


def sum_manual_consumer_lag_baseline_view(view: ManualConsumerLagBaselineView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_priority = int(view.priority)
    return float(parsed_schema_version) + float(parsed_priority)


@dataclass
class ManualConsumerLagBaselineReport:
    """Totals of manual consumer lag baselines by channel."""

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


def build_manual_consumer_lag_baseline_report(
    title: str,
    items: list[ManualConsumerLagBaseline],
    clock: Clock,
) -> ManualConsumerLagBaselineReport:
    groups: dict[str, list[ManualConsumerLagBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConsumerLagBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ManualConsumerLagBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConsumerLagBaselineWorkflow:
    """Moves manual consumer lag baselines through their life cycle and keeps a journal of what it did."""

    store: ManualConsumerLagBaselineStore
    validator: ManualConsumerLagBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ManualConsumerLagBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsumerLagBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsumerLagBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag baseline {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_consumer_lag_baseline_workflow(
    store: ManualConsumerLagBaselineStore,
    clock: Clock,
) -> ManualConsumerLagBaselineWorkflow:
    return ManualConsumerLagBaselineWorkflow(
        store=store,
        validator=default_manual_consumer_lag_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_consumer_lag_baseline_engine(),
    )


def classify_manual_consumer_lag_baseline(score: float) -> str:
    """Names the band a manual consumer lag baseline score falls in."""
    if score < 27.7:
        return "medium"
    if score < 50.9:
        return "elevated"
    if score < 68.4:
        return "critical"
    return "low"


def manual_consumer_lag_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_manual_consumer_lag_baseline_code(code: str) -> str:
    """Puts a manual consumer lag baseline code in its canonical MCLB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCLB-"):
        return clean
    return f"MCLB-{clean.replace(' ', '-')}"
