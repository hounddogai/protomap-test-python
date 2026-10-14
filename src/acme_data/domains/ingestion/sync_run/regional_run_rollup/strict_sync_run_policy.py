"""Strict sync run policies: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSyncRunPolicyStatus(StrEnum):
    """Where a strict sync run policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictSyncRunPolicy:
    """A strict sync run policy. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    priority: int
    schema_version: int
    window_days: int
    status: StrictSyncRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSyncRunPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictSyncRunPolicyStatus) -> bool:
        match self.status:
            case StrictSyncRunPolicyStatus.DRAFT:
                return next_ == StrictSyncRunPolicyStatus.ACTIVE or next_ == StrictSyncRunPolicyStatus.CLOSED
            case StrictSyncRunPolicyStatus.PENDING:
                return next_ == StrictSyncRunPolicyStatus.CLOSED
            case StrictSyncRunPolicyStatus.ACTIVE:
                match next_:
                    case StrictSyncRunPolicyStatus.CLOSED:
                        return True
                return False
            case StrictSyncRunPolicyStatus.SUSPENDED:
                match next_:
                    case StrictSyncRunPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSyncRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict sync run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(float(self.schema_version) * float(self.priority), 2)

    def copy(self) -> StrictSyncRunPolicy:
        return StrictSyncRunPolicy(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            priority=self.priority,
            schema_version=self.schema_version,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_sync_run_policy(code: str, title: str) -> StrictSyncRunPolicy:
    """Starts a strict sync run policy in status draft."""
    return StrictSyncRunPolicy(
        code=code,
        title=title,
        model_id="",
        priority=0,
        schema_version=0,
        window_days=0,
        status=StrictSyncRunPolicyStatus.DRAFT,
    )


class StrictSyncRunPolicyRule(Protocol):
    """A rule a strict sync run policy must pass. Check returns its problems, or none."""

    def check(self, item: StrictSyncRunPolicy) -> list[str]: ...


@dataclass
class StrictSyncRunPolicyTitleLengthRule:
    max_length: int

    def check(self, item: StrictSyncRunPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSyncRunPolicyRequiredTitleRule:
    message: str

    def check(self, item: StrictSyncRunPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSyncRunPolicyPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictSyncRunPolicy) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class StrictSyncRunPolicyRequiredCodeRule:
    message: str

    def check(self, item: StrictSyncRunPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSyncRunPolicyRequiredModelIdRule:
    message: str

    def check(self, item: StrictSyncRunPolicy) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSyncRunPolicyValidator:
    """Runs every rule of a strict sync run policy."""

    rules: list[StrictSyncRunPolicyRule]

    def validate(self, item: StrictSyncRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSyncRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSyncRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_sync_run_policy_validator() -> StrictSyncRunPolicyValidator:
    return StrictSyncRunPolicyValidator(
        rules=[StrictSyncRunPolicyTitleLengthRule(max_length=3600), StrictSyncRunPolicyRequiredTitleRule(message="strict sync run policy needs a value"), StrictSyncRunPolicyPriorityRangeRule(min=120, max=86400), StrictSyncRunPolicyRequiredCodeRule(message="strict sync run policy needs an entry"), StrictSyncRunPolicyRequiredModelIdRule(message="strict sync run policy needs an entry")],
    )


class StrictSyncRunPolicyStore(Protocol):
    """Keeps strict sync run policies by code."""

    def find(self, code: str) -> StrictSyncRunPolicy | None: ...

    def save(self, item: StrictSyncRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSyncRunPolicy]: ...


@dataclass
class MemoryStrictSyncRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSyncRunPolicy]
    order: list[str]

    def find(self, code: str) -> StrictSyncRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSyncRunPolicy) -> None:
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

    def list(self) -> list[StrictSyncRunPolicy]:
        out: list[StrictSyncRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_sync_run_policy_store() -> StrictSyncRunPolicyStore:
    return MemoryStrictSyncRunPolicyStore(items={}, order=[])


@dataclass
class CachedStrictSyncRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSyncRunPolicyStore
    entries: dict[str, StrictSyncRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSyncRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSyncRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSyncRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSyncRunPolicy]:
        return self.inner.list()


def new_cached_strict_sync_run_policy_store(
    inner: MemoryStrictSyncRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> StrictSyncRunPolicyStore:
    return CachedStrictSyncRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSyncRunPolicyQuery:
    """Selects strict sync run policies. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSyncRunPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSyncRunPolicy]) -> list[StrictSyncRunPolicy]:
        matched: list[StrictSyncRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_sync_run_policies(
    store: StrictSyncRunPolicyStore,
    query: StrictSyncRunPolicyQuery,
) -> list[StrictSyncRunPolicy]:
    return query.apply(store.list())


class StrictSyncRunPolicyFactor(Protocol):
    """One step of the strict sync run policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSyncRunPolicy, value: float) -> float: ...


@dataclass
class TitleStrictSyncRunPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictSyncRunPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStrictSyncRunPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictSyncRunPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictSyncRunPolicyWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: StrictSyncRunPolicy, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class StrictSyncRunPolicyEngine:
    """Runs the strict sync run policy steps in order and keeps a trace of each."""

    steps: list[StrictSyncRunPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictSyncRunPolicy) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictSyncRunPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_sync_run_policy_engine(flags: Registry) -> StrictSyncRunPolicyEngine:
    return StrictSyncRunPolicyEngine(
        steps=[TitleStrictSyncRunPolicyAdjuster(factors={"retail": 0.75, "central": 0.94, "west": 1.02}), FlaggedStrictSyncRunPolicyAdjuster(flags=flags, flag="strict-sync-run-policy-default", percent=-1.8), StrictSyncRunPolicyWindowDaysOffsetAdjuster(weight=0.8)],
        trace=[],
        floor=1.8,
        ceiling=59064.5,
    )


@dataclass
class StrictSyncRunPolicyView:
    """How screens and exports show a strict sync run policy."""

    code: str
    title_text: str
    model_id: str
    priority: str
    schema_version: str
    window_days_text: str
    status_label: str


def to_strict_sync_run_policy_view(item: StrictSyncRunPolicy) -> StrictSyncRunPolicyView:
    return StrictSyncRunPolicyView(
        code=item.code,
        title_text=item.title,
        model_id=truncate(item.model_id, 80),
        priority=str(item.priority),
        schema_version=str(item.schema_version),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_strict_sync_run_policy_views(items: list[StrictSyncRunPolicy]) -> list[StrictSyncRunPolicyView]:
    views: list[StrictSyncRunPolicyView] = []
    for item in items:
        views.append(to_strict_sync_run_policy_view(item))
    return views


def sum_strict_sync_run_policy_view(view: StrictSyncRunPolicyView) -> float:
    parsed_priority = int(view.priority)
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_priority) + float(parsed_schema_version) + float(parsed_window_days)


@dataclass
class StrictSyncRunPolicyReport:
    """Totals of strict sync run policies by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_sync_run_policy_report(
    title: str,
    items: list[StrictSyncRunPolicy],
    clock: Clock,
) -> StrictSyncRunPolicyReport:
    groups: dict[str, list[StrictSyncRunPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictSyncRunPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return StrictSyncRunPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictSyncRunPolicyWorkflow:
    """Moves strict sync run policies through their life cycle and keeps a journal of what it did."""

    store: StrictSyncRunPolicyStore
    validator: StrictSyncRunPolicyValidator
    clock: Clock
    journal: list[str]
    engine: StrictSyncRunPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict sync run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictSyncRunPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict sync run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictSyncRunPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict sync run policy {code} not found")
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


def new_strict_sync_run_policy_workflow(
    store: StrictSyncRunPolicyStore,
    clock: Clock,
    flags: Registry,
) -> StrictSyncRunPolicyWorkflow:
    return StrictSyncRunPolicyWorkflow(
        store=store,
        validator=default_strict_sync_run_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_sync_run_policy_engine(flags),
    )


def merge_strict_sync_run_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_sync_run_policy(score: float) -> str:
    """Names the band a strict sync run policy score falls in."""
    if score < 26.2:
        return "critical"
    if score < 78.9:
        return "watch"
    if score < 89.5:
        return "high"
    return "elevated"


def strict_sync_run_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
