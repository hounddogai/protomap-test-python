"""Legacy schedule rollups: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_proposal.notebook_tier import (
    NotebookTier,
    classify_notebook_tier,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyScheduleRollupStatus(StrEnum):
    """Where a legacy schedule rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyScheduleRollup:
    """One legacy schedule rollup, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    freshness_hours: int
    approved: bool
    status: LegacyScheduleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleRollupStatus) -> bool:
        match self.status:
            case LegacyScheduleRollupStatus.PLANNED:
                match next_:
                    case LegacyScheduleRollupStatus.SCHEDULED:
                        return True
                return False
            case LegacyScheduleRollupStatus.SCHEDULED:
                return next_ == LegacyScheduleRollupStatus.IN_PROGRESS
            case LegacyScheduleRollupStatus.IN_PROGRESS:
                return next_ == LegacyScheduleRollupStatus.CANCELLED
            case LegacyScheduleRollupStatus.COMPLETED:
                return next_ == LegacyScheduleRollupStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyScheduleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.revision), 2)

    def copy(self) -> LegacyScheduleRollup:
        return LegacyScheduleRollup(
            code=self.code,
            label=self.label,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_schedule_rollup(code: str, label: str) -> LegacyScheduleRollup:
    """Starts a legacy schedule rollup in status planned."""
    return LegacyScheduleRollup(
        code=code,
        label=label,
        revision=0,
        freshness_hours=0,
        approved=False,
        status=LegacyScheduleRollupStatus.PLANNED,
    )


class LegacyScheduleRollupRule(Protocol):
    """A rule a legacy schedule rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleRollup) -> list[str]: ...


@dataclass
class LegacyScheduleRollupApprovedGuardRule:
    limit: int

    def check(self, item: LegacyScheduleRollup) -> list[str]:
        if item.approved and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while approved"]
        return []


@dataclass
class LegacyScheduleRollupCodeLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleRollupRequiredCodeRule:
    message: str

    def check(self, item: LegacyScheduleRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleRollupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyScheduleRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class LegacyScheduleRollupValidator:
    """Runs every rule of a legacy schedule rollup."""

    rules: list[LegacyScheduleRollupRule]

    def validate(self, item: LegacyScheduleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyScheduleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_rollup_validator() -> LegacyScheduleRollupValidator:
    return LegacyScheduleRollupValidator(
        rules=[LegacyScheduleRollupApprovedGuardRule(limit=255), LegacyScheduleRollupCodeLengthRule(max_length=120), LegacyScheduleRollupRequiredCodeRule(message="legacy schedule rollup needs a value"), LegacyScheduleRollupAllowedLabelRule(allowed=["regional"])],
    )


class LegacyScheduleRollupStore(Protocol):
    """Keeps legacy schedule rollups by code."""

    def find(self, code: str) -> LegacyScheduleRollup | None: ...

    def save(self, item: LegacyScheduleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleRollup]: ...


@dataclass
class MemoryLegacyScheduleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleRollup]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleRollup) -> None:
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

    def list(self) -> list[LegacyScheduleRollup]:
        out: list[LegacyScheduleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_rollup_store() -> LegacyScheduleRollupStore:
    return MemoryLegacyScheduleRollupStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleRollupStore
    entries: dict[str, LegacyScheduleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleRollup]:
        return self.inner.list()


def new_cached_legacy_schedule_rollup_store(
    inner: MemoryLegacyScheduleRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleRollupStore:
    return CachedLegacyScheduleRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleRollupQuery:
    """Selects legacy schedule rollups. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleRollup]) -> list[LegacyScheduleRollup]:
        matched: list[LegacyScheduleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_rollups(
    store: LegacyScheduleRollupStore,
    query: LegacyScheduleRollupQuery,
) -> list[LegacyScheduleRollup]:
    return query.apply(store.list())


@dataclass
class LegacyScheduleRollupView:
    """How screens and exports show a legacy schedule rollup."""

    code: str
    label: str
    revision_text: str
    freshness_hours_text: str
    approved: str
    status_label: str


def to_legacy_schedule_rollup_view(item: LegacyScheduleRollup) -> LegacyScheduleRollupView:
    return LegacyScheduleRollupView(
        code=item.code,
        label=truncate(item.label, 64),
        revision_text=str(item.revision),
        freshness_hours_text=str(item.freshness_hours),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_schedule_rollup_views(items: list[LegacyScheduleRollup]) -> list[LegacyScheduleRollupView]:
    views: list[LegacyScheduleRollupView] = []
    for item in items:
        views.append(to_legacy_schedule_rollup_view(item))
    return views


def sum_legacy_schedule_rollup_view(view: LegacyScheduleRollupView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_revision) + float(parsed_freshness_hours)


@dataclass
class LegacyScheduleRollupReport:
    """Totals of legacy schedule rollups by label."""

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


def build_legacy_schedule_rollup_report(
    title: str,
    items: list[LegacyScheduleRollup],
    clock: Clock,
) -> LegacyScheduleRollupReport:
    groups: dict[str, list[LegacyScheduleRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyScheduleRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LegacyScheduleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_schedule_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_legacy_schedule_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-schedule-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_schedule_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20097.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20097.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_schedule_rollup(score: float) -> str:
    """Names the band a legacy schedule rollup score falls in."""
    if score < 1.3:
        return "watch"
    if score < 6.2:
        return "high"
    if score < 78.9:
        return "ok"
    if score < 93.8:
        return "minimal"
    return "elevated"


def summarize_notebook_tiers_for_rollup(items: list[NotebookTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_schedule_rollups_from_tier(items: list[NotebookTier]) -> list[LegacyScheduleRollup]:
    out: list[LegacyScheduleRollup] = []
    for item in items:
        derived = new_legacy_schedule_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_legacy_schedule_rollup(item: LegacyScheduleRollup) -> str:
    return classify_notebook_tier(item.projected_value())
