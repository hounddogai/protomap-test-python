"""Manual notebook plans: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.estimate.snapshot_estimate import classify_snapshot_estimate
from acme_data.domains.notebooks.snapshot.estimate.snapshot_target import SnapshotTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualNotebookPlanStatus(StrEnum):
    """Where a manual notebook plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualNotebookPlan:
    """A manual notebook plan. Its code is unique within a tenant."""

    code: str
    title: str
    batch_size: int
    checksum: str
    contact_email: str
    attempts: int
    owner_team: str
    column: str
    archived: bool
    version: int
    status: ManualNotebookPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualNotebookPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualNotebookPlanStatus) -> bool:
        match self.status:
            case ManualNotebookPlanStatus.NEW:
                match next_:
                    case ManualNotebookPlanStatus.QUEUED | ManualNotebookPlanStatus.DONE:
                        return True
                return False
            case ManualNotebookPlanStatus.QUEUED:
                return next_ == ManualNotebookPlanStatus.DONE or next_ == ManualNotebookPlanStatus.FAILED
            case ManualNotebookPlanStatus.RUNNING:
                match next_:
                    case ManualNotebookPlanStatus.DONE | ManualNotebookPlanStatus.FAILED:
                        return True
                return False
            case ManualNotebookPlanStatus.DONE:
                match next_:
                    case ManualNotebookPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualNotebookPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual notebook plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) + float(self.version), 2)

    def copy(self) -> ManualNotebookPlan:
        return ManualNotebookPlan(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            checksum=self.checksum,
            contact_email=self.contact_email,
            attempts=self.attempts,
            owner_team=self.owner_team,
            column=self.column,
            archived=self.archived,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_notebook_plan(code: str, title: str) -> ManualNotebookPlan:
    """Starts a manual notebook plan in status new."""
    return ManualNotebookPlan(
        code=code,
        title=title,
        batch_size=0,
        checksum="",
        contact_email="",
        attempts=0,
        owner_team="",
        column="",
        archived=False,
        version=0,
        status=ManualNotebookPlanStatus.NEW,
    )


class ManualNotebookPlanRule(Protocol):
    """A rule a manual notebook plan must pass. Check returns its problems, or none."""

    def check(self, item: ManualNotebookPlan) -> list[str]: ...


@dataclass
class ManualNotebookPlanVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualNotebookPlan) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualNotebookPlanArchivedGuardRule:
    limit: int

    def check(self, item: ManualNotebookPlan) -> list[str]:
        if item.archived and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while archived"]
        return []


@dataclass
class ManualNotebookPlanContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualNotebookPlan) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualNotebookPlanTitleLengthRule:
    max_length: int

    def check(self, item: ManualNotebookPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualNotebookPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualNotebookPlan) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualNotebookPlanCodePrefixRule:
    prefix: str

    def check(self, item: ManualNotebookPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualNotebookPlanValidator:
    """Runs every rule of a manual notebook plan."""

    rules: list[ManualNotebookPlanRule]

    def validate(self, item: ManualNotebookPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualNotebookPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualNotebookPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_notebook_plan_validator() -> ManualNotebookPlanValidator:
    return ManualNotebookPlanValidator(
        rules=[ManualNotebookPlanVersionRangeRule(min=16, max=3600), ManualNotebookPlanArchivedGuardRule(limit=1000), ManualNotebookPlanContactEmailLengthRule(max_length=120), ManualNotebookPlanTitleLengthRule(max_length=120), ManualNotebookPlanBatchSizeRangeRule(min=64, max=1000), ManualNotebookPlanCodePrefixRule(prefix="X")],
    )


class ManualNotebookPlanStore(Protocol):
    """Keeps manual notebook plans by code."""

    def find(self, code: str) -> ManualNotebookPlan | None: ...

    def save(self, item: ManualNotebookPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualNotebookPlan]: ...


@dataclass
class MemoryManualNotebookPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualNotebookPlan]
    order: list[str]

    def find(self, code: str) -> ManualNotebookPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualNotebookPlan) -> None:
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

    def list(self) -> list[ManualNotebookPlan]:
        out: list[ManualNotebookPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_notebook_plan_store() -> ManualNotebookPlanStore:
    return MemoryManualNotebookPlanStore(items={}, order=[])


@dataclass
class CachedManualNotebookPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualNotebookPlanStore
    entries: dict[str, ManualNotebookPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualNotebookPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualNotebookPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualNotebookPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualNotebookPlan]:
        return self.inner.list()


def new_cached_manual_notebook_plan_store(
    inner: MemoryManualNotebookPlanStore,
    ttl: int,
    clock: Clock,
) -> ManualNotebookPlanStore:
    return CachedManualNotebookPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualNotebookPlanQuery:
    """Selects manual notebook plans. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualNotebookPlan) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualNotebookPlan]) -> list[ManualNotebookPlan]:
        matched: list[ManualNotebookPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_notebook_plans(
    store: ManualNotebookPlanStore,
    query: ManualNotebookPlanQuery,
) -> list[ManualNotebookPlan]:
    return query.apply(store.list())


@dataclass
class ManualNotebookPlanView:
    """How screens and exports show a manual notebook plan."""

    code: str
    title: str
    batch_size: str
    checksum_text: str
    contact_email_text: str
    attempts_text: str
    owner_team: str
    column_text: str
    archived: str
    version_text: str
    status_label: str


def to_manual_notebook_plan_view(item: ManualNotebookPlan) -> ManualNotebookPlanView:
    return ManualNotebookPlanView(
        code=item.code,
        title=item.title,
        batch_size=str(item.batch_size),
        checksum_text=truncate(item.checksum, 64),
        contact_email_text=item.contact_email,
        attempts_text=str(item.attempts),
        owner_team=item.owner_team,
        column_text=item.column,
        archived=f"{item.archived}",
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_notebook_plan_views(items: list[ManualNotebookPlan]) -> list[ManualNotebookPlanView]:
    views: list[ManualNotebookPlanView] = []
    for item in items:
        views.append(to_manual_notebook_plan_view(item))
    return views


def sum_manual_notebook_plan_view(view: ManualNotebookPlanView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts_text)
    parsed_version = int(view.version_text)
    return float(parsed_batch_size) + float(parsed_attempts) + float(parsed_version)


@dataclass
class ManualNotebookPlanReport:
    """Totals of manual notebook plans by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_manual_notebook_plan_report(
    title: str,
    items: list[ManualNotebookPlan],
    clock: Clock,
) -> ManualNotebookPlanReport:
    groups: dict[str, list[ManualNotebookPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualNotebookPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return ManualNotebookPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_notebook_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_notebook_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26955.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_notebook_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_notebook_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_snapshot_targets_for_plan(items: list[SnapshotTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_notebook_plans_from_target(items: list[SnapshotTarget]) -> list[ManualNotebookPlan]:
    out: list[ManualNotebookPlan] = []
    for item in items:
        derived = new_manual_notebook_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_manual_notebook_plan(item: ManualNotebookPlan) -> str:
    return classify_snapshot_estimate(item.weighted_volume())
