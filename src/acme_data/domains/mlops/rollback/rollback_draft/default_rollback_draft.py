"""Default rollback drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.assignment.batched_evaluation_assignment import BatchedEvaluationAssignment
from acme_data.domains.mlops.evaluation.assignment.evaluation_override import evaluation_override_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultRollbackDraftStatus(StrEnum):
    """Where a default rollback draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultRollbackDraft:
    """A default rollback draft. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    created_at: int
    window_days: int
    duration_minutes: int
    sample_rate: float
    channel: str
    accuracy: float
    partition: str
    status: DefaultRollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRollbackDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultRollbackDraftStatus) -> bool:
        match self.status:
            case DefaultRollbackDraftStatus.REQUESTED:
                return next_ == DefaultRollbackDraftStatus.REVOKED or next_ == DefaultRollbackDraftStatus.EXPIRED
            case DefaultRollbackDraftStatus.GRANTED:
                match next_:
                    case DefaultRollbackDraftStatus.REVOKED | DefaultRollbackDraftStatus.EXPIRED:
                        return True
                return False
            case DefaultRollbackDraftStatus.REVOKED:
                match next_:
                    case DefaultRollbackDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultRollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) - self.sample_rate, 2)

    def copy(self) -> DefaultRollbackDraft:
        return DefaultRollbackDraft(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            created_at=self.created_at,
            window_days=self.window_days,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            channel=self.channel,
            accuracy=self.accuracy,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_rollback_draft(code: str, name: str) -> DefaultRollbackDraft:
    """Starts a default rollback draft in status requested."""
    return DefaultRollbackDraft(
        code=code,
        name=name,
        schema_version=0,
        created_at=0,
        window_days=0,
        duration_minutes=0,
        sample_rate=0.0,
        channel="",
        accuracy=0.0,
        partition="",
        status=DefaultRollbackDraftStatus.REQUESTED,
    )


class DefaultRollbackDraftRule(Protocol):
    """A rule a default rollback draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRollbackDraft) -> list[str]: ...


@dataclass
class DefaultRollbackDraftWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRollbackDraft) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultRollbackDraftRequiredNameRule:
    message: str

    def check(self, item: DefaultRollbackDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackDraftRequiredPartitionRule:
    message: str

    def check(self, item: DefaultRollbackDraft) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackDraftValidator:
    """Runs every rule of a default rollback draft."""

    rules: list[DefaultRollbackDraftRule]

    def validate(self, item: DefaultRollbackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultRollbackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRollbackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rollback_draft_validator() -> DefaultRollbackDraftValidator:
    return DefaultRollbackDraftValidator(
        rules=[DefaultRollbackDraftWindowDaysRangeRule(min=1000, max=86400), DefaultRollbackDraftRequiredNameRule(message="default rollback draft needs an entry"), DefaultRollbackDraftRequiredPartitionRule(message="default rollback draft needs a value")],
    )


class DefaultRollbackDraftStore(Protocol):
    """Keeps default rollback drafts by code."""

    def find(self, code: str) -> DefaultRollbackDraft | None: ...

    def save(self, item: DefaultRollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRollbackDraft]: ...


@dataclass
class MemoryDefaultRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRollbackDraft]
    order: list[str]

    def find(self, code: str) -> DefaultRollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRollbackDraft) -> None:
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

    def list(self) -> list[DefaultRollbackDraft]:
        out: list[DefaultRollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rollback_draft_store() -> DefaultRollbackDraftStore:
    return MemoryDefaultRollbackDraftStore(items={}, order=[])


@dataclass
class CachedDefaultRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRollbackDraftStore
    entries: dict[str, DefaultRollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRollbackDraft]:
        return self.inner.list()


def new_cached_default_rollback_draft_store(
    inner: MemoryDefaultRollbackDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultRollbackDraftStore:
    return CachedDefaultRollbackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRollbackDraftQuery:
    """Selects default rollback drafts. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRollbackDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRollbackDraft]) -> list[DefaultRollbackDraft]:
        matched: list[DefaultRollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rollback_drafts(
    store: DefaultRollbackDraftStore,
    query: DefaultRollbackDraftQuery,
) -> list[DefaultRollbackDraft]:
    return query.apply(store.list())


class DefaultRollbackDraftStep(Protocol):
    """One step of the default rollback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float: ...


@dataclass
class ChannelDefaultRollbackDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultRollbackDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultRollbackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultRollbackDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultRollbackDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultRollbackDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultRollbackDraftEngine:
    """Runs the default rollback draft steps in order and keeps a trace of each."""

    steps: list[DefaultRollbackDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultRollbackDraft) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultRollbackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_rollback_draft_engine() -> DefaultRollbackDraftEngine:
    return DefaultRollbackDraftEngine(
        steps=[ChannelDefaultRollbackDraftAdjuster(factors={"central": 1.29, "retail": 0.83, "east": 0.86}), RoundingDefaultRollbackDraftAdjuster(step=0.05), TieredDefaultRollbackDraftAdjuster(bounds=[2315.0, 7804.0], rates=[0.99, 1.19]), CapDefaultRollbackDraftAdjuster(cap=26692.0), MinimumDefaultRollbackDraftAdjuster(minimum=49.4)],
        trace=[],
        floor=3.2,
        ceiling=66617.6,
    )


@dataclass
class DefaultRollbackDraftView:
    """How screens and exports show a default rollback draft."""

    code_text: str
    name: str
    schema_version_text: str
    created_at: str
    window_days: str
    duration_minutes: str
    sample_rate: str
    channel: str
    accuracy_text: str
    partition: str
    status_label: str


def to_default_rollback_draft_view(item: DefaultRollbackDraft) -> DefaultRollbackDraftView:
    return DefaultRollbackDraftView(
        code_text=item.code,
        name=item.name,
        schema_version_text=str(item.schema_version),
        created_at=str(item.created_at),
        window_days=str(item.window_days),
        duration_minutes=str(item.duration_minutes),
        sample_rate=format(item.sample_rate, ".2f"),
        channel=item.channel,
        accuracy_text=format(item.accuracy, ".2f"),
        partition=truncate(item.partition, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_rollback_draft_views(items: list[DefaultRollbackDraft]) -> list[DefaultRollbackDraftView]:
    views: list[DefaultRollbackDraftView] = []
    for item in items:
        views.append(to_default_rollback_draft_view(item))
    return views


def sum_default_rollback_draft_view(view: DefaultRollbackDraftView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_created_at = int(view.created_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_schema_version) + float(parsed_created_at) + float(parsed_window_days)


@dataclass
class DefaultRollbackDraftReport:
    """Totals of default rollback drafts by channel."""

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


def build_default_rollback_draft_report(
    title: str,
    items: list[DefaultRollbackDraft],
    clock: Clock,
) -> DefaultRollbackDraftReport:
    groups: dict[str, list[DefaultRollbackDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultRollbackDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return DefaultRollbackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultRollbackDraftService:
    """Moves default rollback drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultRollbackDraftStore
    validator: DefaultRollbackDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultRollbackDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rollback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultRollbackDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rollback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultRollbackDraftStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rollback draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_rollback_draft_service(
    store: DefaultRollbackDraftStore,
    clock: Clock,
) -> DefaultRollbackDraftService:
    return DefaultRollbackDraftService(
        store=store,
        validator=default_default_rollback_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_rollback_draft_engine(),
    )


def classify_default_rollback_draft(score: float) -> str:
    """Names the band a default rollback draft score falls in."""
    if score < 51.8:
        return "high"
    if score < 90.3:
        return "ok"
    if score < 95.4:
        return "minimal"
    return "medium"


def probe_default_rollback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rollback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_rollback_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_rollback_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26262.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26262.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_evaluation_assignments_for_draft(
    items: list[BatchedEvaluationAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_default_rollback_drafts_from_assignment(
    items: list[BatchedEvaluationAssignment],
) -> list[DefaultRollbackDraft]:
    out: list[DefaultRollbackDraft] = []
    for item in items:
        derived = new_default_rollback_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_default_rollback_draft(item: DefaultRollbackDraft) -> str:
    return evaluation_override_bucket(item.net_load())
