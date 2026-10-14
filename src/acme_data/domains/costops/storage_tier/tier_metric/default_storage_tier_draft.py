"""Default storage tier drafts: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.regional_cost_allocation.query_cost_request import (
    QueryCostRequest,
    query_cost_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultStorageTierDraftStatus(StrEnum):
    """Where a default storage tier draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultStorageTierDraft:
    """A default storage tier draft. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    version: int
    weight: float
    segment: str
    model_id: str
    floor_value: float
    job_id: str
    starts_at: int
    dataset_id: str
    status: DefaultStorageTierDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStorageTierDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultStorageTierDraftStatus) -> bool:
        match self.status:
            case DefaultStorageTierDraftStatus.IDLE:
                match next_:
                    case DefaultStorageTierDraftStatus.READY:
                        return True
                return False
            case DefaultStorageTierDraftStatus.WARMING:
                return next_ == DefaultStorageTierDraftStatus.STOPPED
            case DefaultStorageTierDraftStatus.READY:
                match next_:
                    case DefaultStorageTierDraftStatus.DRAINING | DefaultStorageTierDraftStatus.STOPPED:
                        return True
                return False
            case DefaultStorageTierDraftStatus.DRAINING:
                return next_ == DefaultStorageTierDraftStatus.STOPPED
        return False

    def move_to(self, next_: DefaultStorageTierDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default storage tier draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.limit) * self.floor_value, 2)

    def copy(self) -> DefaultStorageTierDraft:
        return DefaultStorageTierDraft(
            code=self.code,
            label=self.label,
            limit=self.limit,
            version=self.version,
            weight=self.weight,
            segment=self.segment,
            model_id=self.model_id,
            floor_value=self.floor_value,
            job_id=self.job_id,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_storage_tier_draft(code: str, label: str) -> DefaultStorageTierDraft:
    """Starts a default storage tier draft in status idle."""
    return DefaultStorageTierDraft(
        code=code,
        label=label,
        limit=0,
        version=0,
        weight=0.0,
        segment="",
        model_id="",
        floor_value=0.0,
        job_id="",
        starts_at=0,
        dataset_id="",
        status=DefaultStorageTierDraftStatus.IDLE,
    )


class DefaultStorageTierDraftRule(Protocol):
    """A rule a default storage tier draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStorageTierDraft) -> list[str]: ...


@dataclass
class DefaultStorageTierDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DefaultStorageTierDraftAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is duplicated"]
        return []


@dataclass
class DefaultStorageTierDraftRequiredLabelRule:
    message: str

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStorageTierDraftLabelLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierDraftModelIdLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierDraftCodeLengthRule:
    max_length: int

    def check(self, item: DefaultStorageTierDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStorageTierDraftValidator:
    """Runs every rule of a default storage tier draft."""

    rules: list[DefaultStorageTierDraftRule]

    def validate(self, item: DefaultStorageTierDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultStorageTierDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStorageTierDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_storage_tier_draft_validator() -> DefaultStorageTierDraftValidator:
    return DefaultStorageTierDraftValidator(
        rules=[DefaultStorageTierDraftWeightRangeRule(min=4.9, max=331.6), DefaultStorageTierDraftAllowedSegmentRule(allowed=["default"]), DefaultStorageTierDraftRequiredLabelRule(message="default storage tier draft needs this field"), DefaultStorageTierDraftLabelLengthRule(max_length=1000), DefaultStorageTierDraftModelIdLengthRule(max_length=32), DefaultStorageTierDraftCodeLengthRule(max_length=86400)],
    )


class DefaultStorageTierDraftStore(Protocol):
    """Keeps default storage tier drafts by code."""

    def find(self, code: str) -> DefaultStorageTierDraft | None: ...

    def save(self, item: DefaultStorageTierDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultStorageTierDraft]: ...


@dataclass
class MemoryDefaultStorageTierDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultStorageTierDraft]
    order: list[str]

    def find(self, code: str) -> DefaultStorageTierDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultStorageTierDraft) -> None:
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

    def list(self) -> list[DefaultStorageTierDraft]:
        out: list[DefaultStorageTierDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_storage_tier_draft_store() -> DefaultStorageTierDraftStore:
    return MemoryDefaultStorageTierDraftStore(items={}, order=[])


@dataclass
class CachedDefaultStorageTierDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultStorageTierDraftStore
    entries: dict[str, DefaultStorageTierDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultStorageTierDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultStorageTierDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultStorageTierDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultStorageTierDraft]:
        return self.inner.list()


def new_cached_default_storage_tier_draft_store(
    inner: MemoryDefaultStorageTierDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultStorageTierDraftStore:
    return CachedDefaultStorageTierDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultStorageTierDraftQuery:
    """Selects default storage tier drafts. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultStorageTierDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultStorageTierDraft]) -> list[DefaultStorageTierDraft]:
        matched: list[DefaultStorageTierDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_storage_tier_drafts(
    store: DefaultStorageTierDraftStore,
    query: DefaultStorageTierDraftQuery,
) -> list[DefaultStorageTierDraft]:
    return query.apply(store.list())


@dataclass
class DefaultStorageTierDraftView:
    """How screens and exports show a default storage tier draft."""

    code_text: str
    label_text: str
    limit: str
    version_text: str
    weight: str
    segment_text: str
    model_id: str
    floor_value: str
    job_id: str
    starts_at_text: str
    dataset_id_text: str
    status_label: str


def to_default_storage_tier_draft_view(item: DefaultStorageTierDraft) -> DefaultStorageTierDraftView:
    return DefaultStorageTierDraftView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        limit=str(item.limit),
        version_text=str(item.version),
        weight=format(item.weight, ".2f"),
        segment_text=truncate(item.segment, 120),
        model_id=item.model_id,
        floor_value=format(item.floor_value, ".2f"),
        job_id=truncate(item.job_id, 64),
        starts_at_text=str(item.starts_at),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_default_storage_tier_draft_views(items: list[DefaultStorageTierDraft]) -> list[DefaultStorageTierDraftView]:
    views: list[DefaultStorageTierDraftView] = []
    for item in items:
        views.append(to_default_storage_tier_draft_view(item))
    return views


def sum_default_storage_tier_draft_view(view: DefaultStorageTierDraftView) -> float:
    parsed_limit = int(view.limit)
    parsed_version = int(view.version_text)
    parsed_weight = float(view.weight)
    return float(parsed_limit) + float(parsed_version) + parsed_weight


@dataclass
class DefaultStorageTierDraftReport:
    """Totals of default storage tier drafts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_storage_tier_draft_report(
    title: str,
    items: list[DefaultStorageTierDraft],
    clock: Clock,
) -> DefaultStorageTierDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultStorageTierDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultStorageTierDraftService:
    """Moves default storage tier drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultStorageTierDraftStore
    validator: DefaultStorageTierDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default storage tier draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultStorageTierDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default storage tier draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultStorageTierDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_storage_tier_draft_service(
    store: DefaultStorageTierDraftStore,
    clock: Clock,
) -> DefaultStorageTierDraftService:
    return DefaultStorageTierDraftService(
        store=store,
        validator=default_default_storage_tier_draft_validator(),
        clock=clock,
        journal=[],
    )


def default_storage_tier_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_default_storage_tier_draft(score: float) -> str:
    """Names the band a default storage tier draft score falls in."""
    if score < 71.9:
        return "elevated"
    if score < 79.3:
        return "critical"
    return "ok"


def default_storage_tier_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def default_storage_tier_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_cost_requests_for_draft(items: list[QueryCostRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_default_storage_tier_drafts_from_request(items: list[QueryCostRequest]) -> list[DefaultStorageTierDraft]:
    out: list[DefaultStorageTierDraft] = []
    for item in items:
        derived = new_default_storage_tier_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_default_storage_tier_draft(item: DefaultStorageTierDraft) -> str:
    return query_cost_request_bucket(item.net_load())
