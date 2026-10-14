"""Weighted topic audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedTopicAuditStatus(StrEnum):
    """Where a weighted topic audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedTopicAudit:
    """A weighted topic audit as the topic team keeps it."""

    code: str
    name: str
    drift: float
    retries: int
    batch_size: int
    column: str
    margin: float
    category: str
    ratio: float
    score: float
    row_count: int
    status: WeightedTopicAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicAuditStatus) -> bool:
        match self.status:
            case WeightedTopicAuditStatus.NEW:
                return next_ == WeightedTopicAuditStatus.DONE or next_ == WeightedTopicAuditStatus.FAILED
            case WeightedTopicAuditStatus.QUEUED:
                match next_:
                    case WeightedTopicAuditStatus.DONE | WeightedTopicAuditStatus.FAILED:
                        return True
                return False
            case WeightedTopicAuditStatus.RUNNING:
                match next_:
                    case WeightedTopicAuditStatus.DONE:
                        return True
                return False
            case WeightedTopicAuditStatus.DONE:
                return next_ == WeightedTopicAuditStatus.FAILED
        return False

    def move_to(self, next_: WeightedTopicAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted topic audit'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.row_count) + self.margin, 2)

    def copy(self) -> WeightedTopicAudit:
        return WeightedTopicAudit(
            code=self.code,
            name=self.name,
            drift=self.drift,
            retries=self.retries,
            batch_size=self.batch_size,
            column=self.column,
            margin=self.margin,
            category=self.category,
            ratio=self.ratio,
            score=self.score,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_topic_audit(code: str, name: str) -> WeightedTopicAudit:
    """Starts a weighted topic audit in status new."""
    return WeightedTopicAudit(
        code=code,
        name=name,
        drift=0.0,
        retries=0,
        batch_size=0,
        column="",
        margin=0.0,
        category="",
        ratio=0.0,
        score=0.0,
        row_count=0,
        status=WeightedTopicAuditStatus.NEW,
    )


class WeightedTopicAuditRule(Protocol):
    """A rule a weighted topic audit must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTopicAudit) -> list[str]: ...


@dataclass
class WeightedTopicAuditRequiredCategoryRule:
    message: str

    def check(self, item: WeightedTopicAudit) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTopicAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTopicAudit) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTopicAuditRequiredNameRule:
    message: str

    def check(self, item: WeightedTopicAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTopicAuditCodeLengthRule:
    max_length: int

    def check(self, item: WeightedTopicAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicAuditCategoryLengthRule:
    max_length: int

    def check(self, item: WeightedTopicAudit) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicAuditValidator:
    """Runs every rule of a weighted topic audit."""

    rules: list[WeightedTopicAuditRule]

    def validate(self, item: WeightedTopicAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedTopicAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTopicAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_topic_audit_validator() -> WeightedTopicAuditValidator:
    return WeightedTopicAuditValidator(
        rules=[WeightedTopicAuditRequiredCategoryRule(message="weighted topic audit needs an entry"), WeightedTopicAuditRetriesRangeRule(min=32, max=1000), WeightedTopicAuditRequiredNameRule(message="weighted topic audit needs an entry"), WeightedTopicAuditCodeLengthRule(max_length=64), WeightedTopicAuditCategoryLengthRule(max_length=120)],
    )


class WeightedTopicAuditStore(Protocol):
    """Keeps weighted topic audits by code."""

    def find(self, code: str) -> WeightedTopicAudit | None: ...

    def save(self, item: WeightedTopicAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicAudit]: ...


@dataclass
class MemoryWeightedTopicAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicAudit]
    order: list[str]

    def find(self, code: str) -> WeightedTopicAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicAudit) -> None:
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

    def list(self) -> list[WeightedTopicAudit]:
        out: list[WeightedTopicAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_audit_store() -> WeightedTopicAuditStore:
    return MemoryWeightedTopicAuditStore(items={}, order=[])


@dataclass
class CachedWeightedTopicAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicAuditStore
    entries: dict[str, WeightedTopicAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicAudit]:
        return self.inner.list()


def new_cached_weighted_topic_audit_store(
    inner: MemoryWeightedTopicAuditStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicAuditStore:
    return CachedWeightedTopicAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicAuditQuery:
    """Selects weighted topic audits. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicAudit]) -> list[WeightedTopicAudit]:
        matched: list[WeightedTopicAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_audits(
    store: WeightedTopicAuditStore,
    query: WeightedTopicAuditQuery,
) -> list[WeightedTopicAudit]:
    return query.apply(store.list())


class WeightedTopicAuditModifier(Protocol):
    """One step of the weighted topic audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTopicAudit, value: float) -> float: ...


@dataclass
class WeightedTopicAuditRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: WeightedTopicAudit, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CategoryWeightedTopicAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedTopicAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedTopicAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTopicAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedTopicAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedTopicAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedTopicAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedTopicAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedTopicAuditEngine:
    """Runs the weighted topic audit steps in order and keeps a trace of each."""

    steps: list[WeightedTopicAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedTopicAudit) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[WeightedTopicAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_topic_audit_engine(flags: Registry) -> WeightedTopicAuditEngine:
    return WeightedTopicAuditEngine(
        steps=[WeightedTopicAuditRatioOffsetAdjuster(weight=0.11), CategoryWeightedTopicAuditAdjuster(factors={"east": 1.38, "west": 1.34, "north": 1.27}), PercentWeightedTopicAuditAdjuster(percent=21.6), FlaggedWeightedTopicAuditAdjuster(flags=flags, flag="weighted-topic-audit-lenient", percent=3.5), TieredWeightedTopicAuditAdjuster(bounds=[2215.0, 2499.0, 3630.0], rates=[1.02, 1.19, 1.08])],
        trace=[],
        floor=2.8,
        ceiling=79096.5,
    )


@dataclass
class WeightedTopicAuditView:
    """How screens and exports show a weighted topic audit."""

    code: str
    name: str
    drift: str
    retries_text: str
    batch_size: str
    column: str
    margin: str
    category: str
    ratio_text: str
    score: str
    row_count: str
    status_label: str


def to_weighted_topic_audit_view(item: WeightedTopicAudit) -> WeightedTopicAuditView:
    return WeightedTopicAuditView(
        code=truncate(item.code, 40),
        name=item.name,
        drift=format(item.drift, ".2f"),
        retries_text=str(item.retries),
        batch_size=str(item.batch_size),
        column=item.column,
        margin=format(item.margin, ".2f"),
        category=item.category,
        ratio_text=format(item.ratio, ".2f"),
        score=format(item.score, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_topic_audit_views(items: list[WeightedTopicAudit]) -> list[WeightedTopicAuditView]:
    views: list[WeightedTopicAuditView] = []
    for item in items:
        views.append(to_weighted_topic_audit_view(item))
    return views


def sum_weighted_topic_audit_view(view: WeightedTopicAuditView) -> float:
    parsed_drift = float(view.drift)
    parsed_retries = int(view.retries_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_drift + float(parsed_retries) + float(parsed_batch_size)


@dataclass
class WeightedTopicAuditReport:
    """Totals of weighted topic audits by category."""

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


def build_weighted_topic_audit_report(
    title: str,
    items: list[WeightedTopicAudit],
    clock: Clock,
) -> WeightedTopicAuditReport:
    groups: dict[str, list[WeightedTopicAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedTopicAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return WeightedTopicAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedTopicAuditWorkflow:
    """Moves weighted topic audits through their life cycle and keeps a journal of what it did."""

    store: WeightedTopicAuditStore
    validator: WeightedTopicAuditValidator
    clock: Clock
    journal: list[str]
    engine: WeightedTopicAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted topic audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedTopicAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted topic audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedTopicAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted topic audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_topic_audit_workflow(
    store: WeightedTopicAuditStore,
    clock: Clock,
    flags: Registry,
) -> WeightedTopicAuditWorkflow:
    return WeightedTopicAuditWorkflow(
        store=store,
        validator=default_weighted_topic_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_topic_audit_engine(flags),
    )


def weighted_topic_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90729.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90729.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_topic_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-topic-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_topic_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_topic_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
