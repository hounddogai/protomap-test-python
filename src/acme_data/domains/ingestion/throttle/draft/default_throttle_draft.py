"""Default throttle drafts: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.estimate.sync_run_estimate import (
    SyncRunEstimate,
    normalize_sync_run_estimate_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultThrottleDraftStatus(StrEnum):
    """Where a default throttle draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultThrottleDraft:
    """The record of a default throttle draft and its current status."""

    code: str
    title: str
    revision: int
    window_days: int
    description: str
    model_id: str
    contact_email: str
    status: DefaultThrottleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleDraftStatus) -> bool:
        match self.status:
            case DefaultThrottleDraftStatus.DRAFT:
                match next_:
                    case DefaultThrottleDraftStatus.ACTIVE | DefaultThrottleDraftStatus.SUSPENDED:
                        return True
                return False
            case DefaultThrottleDraftStatus.PENDING:
                return next_ == DefaultThrottleDraftStatus.SUSPENDED
            case DefaultThrottleDraftStatus.ACTIVE:
                match next_:
                    case DefaultThrottleDraftStatus.SUSPENDED | DefaultThrottleDraftStatus.CLOSED:
                        return True
                return False
            case DefaultThrottleDraftStatus.SUSPENDED:
                return next_ == DefaultThrottleDraftStatus.CLOSED
        return False

    def move_to(self, next_: DefaultThrottleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'default throttle draft'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.revision) * float(self.window_days), 2)

    def copy(self) -> DefaultThrottleDraft:
        return DefaultThrottleDraft(
            code=self.code,
            title=self.title,
            revision=self.revision,
            window_days=self.window_days,
            description=self.description,
            model_id=self.model_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_throttle_draft(code: str, title: str) -> DefaultThrottleDraft:
    """Starts a default throttle draft in status draft."""
    return DefaultThrottleDraft(
        code=code,
        title=title,
        revision=0,
        window_days=0,
        description="",
        model_id="",
        contact_email="",
        status=DefaultThrottleDraftStatus.DRAFT,
    )


class DefaultThrottleDraftRule(Protocol):
    """A rule a default throttle draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleDraft) -> list[str]: ...


@dataclass
class DefaultThrottleDraftWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultThrottleDraft) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultThrottleDraftRequiredTitleRule:
    message: str

    def check(self, item: DefaultThrottleDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleDraftModelIdLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleDraft) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleDraftRequiredCodeRule:
    message: str

    def check(self, item: DefaultThrottleDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleDraftValidator:
    """Runs every rule of a default throttle draft."""

    rules: list[DefaultThrottleDraftRule]

    def validate(self, item: DefaultThrottleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultThrottleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_draft_validator() -> DefaultThrottleDraftValidator:
    return DefaultThrottleDraftValidator(
        rules=[DefaultThrottleDraftWindowDaysRangeRule(min=32, max=1000), DefaultThrottleDraftRequiredTitleRule(message="default throttle draft needs an entry"), DefaultThrottleDraftModelIdLengthRule(max_length=80), DefaultThrottleDraftRequiredCodeRule(message="default throttle draft needs an entry")],
    )


class DefaultThrottleDraftStore(Protocol):
    """Keeps default throttle drafts by code."""

    def find(self, code: str) -> DefaultThrottleDraft | None: ...

    def save(self, item: DefaultThrottleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleDraft]: ...


@dataclass
class MemoryDefaultThrottleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleDraft]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleDraft) -> None:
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

    def list(self) -> list[DefaultThrottleDraft]:
        out: list[DefaultThrottleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_draft_store() -> DefaultThrottleDraftStore:
    return MemoryDefaultThrottleDraftStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleDraftStore
    entries: dict[str, DefaultThrottleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleDraft]:
        return self.inner.list()


def new_cached_default_throttle_draft_store(
    inner: MemoryDefaultThrottleDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleDraftStore:
    return CachedDefaultThrottleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleDraftQuery:
    """Selects default throttle drafts. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleDraft]) -> list[DefaultThrottleDraft]:
        matched: list[DefaultThrottleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_drafts(
    store: DefaultThrottleDraftStore,
    query: DefaultThrottleDraftQuery,
) -> list[DefaultThrottleDraft]:
    return query.apply(store.list())


class DefaultThrottleDraftStep(Protocol):
    """One step of the default throttle draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultThrottleDraft, value: float) -> float: ...


@dataclass
class DefaultThrottleDraftRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DefaultThrottleDraft, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TitleDefaultThrottleDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultThrottleDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultThrottleDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultThrottleDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultThrottleDraftEngine:
    """Runs the default throttle draft steps in order and keeps a trace of each."""

    steps: list[DefaultThrottleDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultThrottleDraft) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[DefaultThrottleDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_throttle_draft_engine(flags: Registry) -> DefaultThrottleDraftEngine:
    return DefaultThrottleDraftEngine(
        steps=[DefaultThrottleDraftRevisionOffsetAdjuster(weight=1.89), TitleDefaultThrottleDraftAdjuster(factors={"south": 0.96}), FlaggedDefaultThrottleDraftAdjuster(flags=flags, flag="default-throttle-draft-manual", percent=7.0)],
        trace=[],
        floor=4.8,
        ceiling=93556.6,
    )


@dataclass
class DefaultThrottleDraftView:
    """How screens and exports show a default throttle draft."""

    code_text: str
    title: str
    revision: str
    window_days_text: str
    description: str
    model_id_text: str
    contact_email: str
    status_label: str


def to_default_throttle_draft_view(item: DefaultThrottleDraft) -> DefaultThrottleDraftView:
    return DefaultThrottleDraftView(
        code_text=item.code,
        title=truncate(item.title, 40),
        revision=str(item.revision),
        window_days_text=str(item.window_days),
        description=item.description,
        model_id_text=item.model_id,
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_default_throttle_draft_views(items: list[DefaultThrottleDraft]) -> list[DefaultThrottleDraftView]:
    views: list[DefaultThrottleDraftView] = []
    for item in items:
        views.append(to_default_throttle_draft_view(item))
    return views


def sum_default_throttle_draft_view(view: DefaultThrottleDraftView) -> float:
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_revision) + float(parsed_window_days)


@dataclass
class DefaultThrottleDraftReport:
    """Totals of default throttle drafts by title."""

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


def build_default_throttle_draft_report(
    title: str,
    items: list[DefaultThrottleDraft],
    clock: Clock,
) -> DefaultThrottleDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultThrottleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_throttle_draft(score: float) -> str:
    """Names the band a default throttle draft score falls in."""
    if score < 45.2:
        return "minimal"
    if score < 57.8:
        return "low"
    if score < 86.8:
        return "watch"
    if score < 98.9:
        return "elevated"
    return "high"


def probe_default_throttle_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-throttle-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_throttle_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_throttle_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91614.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91614.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_sync_run_estimates_for_draft(items: list[SyncRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_default_throttle_drafts_from_estimate(items: list[SyncRunEstimate]) -> list[DefaultThrottleDraft]:
    out: list[DefaultThrottleDraft] = []
    for item in items:
        derived = new_default_throttle_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_default_throttle_draft(item: DefaultThrottleDraft) -> str:
    return normalize_sync_run_estimate_code(item.code)
