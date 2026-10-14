"""Capped schedule manifests: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.quota.default_parameter_quota import DefaultParameterQuota
from acme_data.domains.notebooks.parameter.quota.manual_parameter_target import (
    normalize_manual_parameter_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedScheduleManifestStatus(StrEnum):
    """Where a capped schedule manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedScheduleManifest:
    """A capped schedule manifest as the schedule team keeps it."""

    code: str
    title: str
    watermark: int
    quantity: int
    reviewer: str
    status: CappedScheduleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedScheduleManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedScheduleManifestStatus) -> bool:
        match self.status:
            case CappedScheduleManifestStatus.DRAFT:
                match next_:
                    case CappedScheduleManifestStatus.PENDING:
                        return True
                return False
            case CappedScheduleManifestStatus.PENDING:
                return next_ == CappedScheduleManifestStatus.SUSPENDED
            case CappedScheduleManifestStatus.ACTIVE:
                match next_:
                    case CappedScheduleManifestStatus.SUSPENDED:
                        return True
                return False
            case CappedScheduleManifestStatus.SUSPENDED:
                return next_ == CappedScheduleManifestStatus.CLOSED
        return False

    def move_to(self, next_: CappedScheduleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schedule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped schedule manifest'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) + float(self.watermark), 2)

    def copy(self) -> CappedScheduleManifest:
        return CappedScheduleManifest(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            quantity=self.quantity,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_schedule_manifest(code: str, title: str) -> CappedScheduleManifest:
    """Starts a capped schedule manifest in status draft."""
    return CappedScheduleManifest(
        code=code,
        title=title,
        watermark=0,
        quantity=0,
        reviewer="",
        status=CappedScheduleManifestStatus.DRAFT,
    )


class CappedScheduleManifestRule(Protocol):
    """A rule a capped schedule manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedScheduleManifest) -> list[str]: ...


@dataclass
class CappedScheduleManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedScheduleManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedScheduleManifestCodePrefixRule:
    prefix: str

    def check(self, item: CappedScheduleManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedScheduleManifestCodeLengthRule:
    max_length: int

    def check(self, item: CappedScheduleManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedScheduleManifestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CappedScheduleManifest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CappedScheduleManifestReviewerLengthRule:
    max_length: int

    def check(self, item: CappedScheduleManifest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedScheduleManifestValidator:
    """Runs every rule of a capped schedule manifest."""

    rules: list[CappedScheduleManifestRule]

    def validate(self, item: CappedScheduleManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedScheduleManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedScheduleManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schedule_manifest_validator() -> CappedScheduleManifestValidator:
    return CappedScheduleManifestValidator(
        rules=[CappedScheduleManifestRequiredCodeRule(message="capped schedule manifest needs an entry"), CappedScheduleManifestCodePrefixRule(prefix="ACM"), CappedScheduleManifestCodeLengthRule(max_length=120), CappedScheduleManifestWatermarkRangeRule(min=16, max=80), CappedScheduleManifestReviewerLengthRule(max_length=16)],
    )


class CappedScheduleManifestStore(Protocol):
    """Keeps capped schedule manifests by code."""

    def find(self, code: str) -> CappedScheduleManifest | None: ...

    def save(self, item: CappedScheduleManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedScheduleManifest]: ...


@dataclass
class MemoryCappedScheduleManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedScheduleManifest]
    order: list[str]

    def find(self, code: str) -> CappedScheduleManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedScheduleManifest) -> None:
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

    def list(self) -> list[CappedScheduleManifest]:
        out: list[CappedScheduleManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schedule_manifest_store() -> CappedScheduleManifestStore:
    return MemoryCappedScheduleManifestStore(items={}, order=[])


@dataclass
class CachedCappedScheduleManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedScheduleManifestStore
    entries: dict[str, CappedScheduleManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedScheduleManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedScheduleManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedScheduleManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedScheduleManifest]:
        return self.inner.list()


def new_cached_capped_schedule_manifest_store(
    inner: MemoryCappedScheduleManifestStore,
    ttl: int,
    clock: Clock,
) -> CappedScheduleManifestStore:
    return CachedCappedScheduleManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedScheduleManifestQuery:
    """Selects capped schedule manifests. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedScheduleManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedScheduleManifest]) -> list[CappedScheduleManifest]:
        matched: list[CappedScheduleManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schedule_manifests(
    store: CappedScheduleManifestStore,
    query: CappedScheduleManifestQuery,
) -> list[CappedScheduleManifest]:
    return query.apply(store.list())


@dataclass
class CappedScheduleManifestView:
    """How screens and exports show a capped schedule manifest."""

    code: str
    title_text: str
    watermark: str
    quantity: str
    reviewer_text: str
    status_label: str


def to_capped_schedule_manifest_view(item: CappedScheduleManifest) -> CappedScheduleManifestView:
    return CappedScheduleManifestView(
        code=item.code,
        title_text=truncate(item.title, 120),
        watermark=str(item.watermark),
        quantity=str(item.quantity),
        reviewer_text=truncate(item.reviewer, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_schedule_manifest_views(items: list[CappedScheduleManifest]) -> list[CappedScheduleManifestView]:
    views: list[CappedScheduleManifestView] = []
    for item in items:
        views.append(to_capped_schedule_manifest_view(item))
    return views


def sum_capped_schedule_manifest_view(view: CappedScheduleManifestView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity)
    return float(parsed_watermark) + float(parsed_quantity)


@dataclass
class CappedScheduleManifestReport:
    """Totals of capped schedule manifests by title."""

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


def build_capped_schedule_manifest_report(
    title: str,
    items: list[CappedScheduleManifest],
    clock: Clock,
) -> CappedScheduleManifestReport:
    groups: dict[str, list[CappedScheduleManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedScheduleManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return CappedScheduleManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedScheduleManifestWorkflow:
    """Moves capped schedule manifests through their life cycle and keeps a journal of what it did."""

    store: CappedScheduleManifestStore
    validator: CappedScheduleManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedScheduleManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schedule manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedScheduleManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_capped_schedule_manifest_workflow(
    store: CappedScheduleManifestStore,
    clock: Clock,
) -> CappedScheduleManifestWorkflow:
    return CappedScheduleManifestWorkflow(
        store=store,
        validator=default_capped_schedule_manifest_validator(),
        clock=clock,
        journal=[],
    )


def merge_capped_schedule_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_schedule_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_schedule_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-schedule-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_schedule_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_default_parameter_quotas_for_manifest(items: list[DefaultParameterQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_capped_schedule_manifests_from_quota(items: list[DefaultParameterQuota]) -> list[CappedScheduleManifest]:
    out: list[CappedScheduleManifest] = []
    for item in items:
        derived = new_capped_schedule_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_capped_schedule_manifest(item: CappedScheduleManifest) -> str:
    return normalize_manual_parameter_target_code(item.code)
