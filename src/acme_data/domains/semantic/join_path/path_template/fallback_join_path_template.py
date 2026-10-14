"""Fallback join path templates: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_schedule.pending_cache_entry_manifest import (
    PendingCacheEntryManifest,
)
from acme_data.domains.semantic.cache_entry.entry_schedule.tiered_cache_entry_schedule import (
    tiered_cache_entry_schedule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class FallbackJoinPathTemplateStatus(StrEnum):
    """Where a fallback join path template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackJoinPathTemplate:
    """A fallback join path template as the join path team keeps it."""

    code: str
    title: str
    label: str
    partition: str
    freshness_hours: int
    bytes_scanned: int
    checksum: str
    segment: str
    model_id: str
    timezone: str
    status: FallbackJoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackJoinPathTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackJoinPathTemplateStatus) -> bool:
        match self.status:
            case FallbackJoinPathTemplateStatus.REQUESTED:
                match next_:
                    case FallbackJoinPathTemplateStatus.GRANTED | FallbackJoinPathTemplateStatus.REVOKED:
                        return True
                return False
            case FallbackJoinPathTemplateStatus.GRANTED:
                return next_ == FallbackJoinPathTemplateStatus.REVOKED or next_ == FallbackJoinPathTemplateStatus.EXPIRED
            case FallbackJoinPathTemplateStatus.REVOKED:
                match next_:
                    case FallbackJoinPathTemplateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackJoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback join path template'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.bytes_scanned) * float(self.freshness_hours), 2)

    def copy(self) -> FallbackJoinPathTemplate:
        return FallbackJoinPathTemplate(
            code=self.code,
            title=self.title,
            label=self.label,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            segment=self.segment,
            model_id=self.model_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_join_path_template(code: str, title: str) -> FallbackJoinPathTemplate:
    """Starts a fallback join path template in status requested."""
    return FallbackJoinPathTemplate(
        code=code,
        title=title,
        label="",
        partition="",
        freshness_hours=0,
        bytes_scanned=0,
        checksum="",
        segment="",
        model_id="",
        timezone="",
        status=FallbackJoinPathTemplateStatus.REQUESTED,
    )


class FallbackJoinPathTemplateRule(Protocol):
    """A rule a fallback join path template must pass. Check returns its problems, or none."""

    def check(self, item: FallbackJoinPathTemplate) -> list[str]: ...


@dataclass
class FallbackJoinPathTemplateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackJoinPathTemplate) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackJoinPathTemplateRequiredTitleRule:
    message: str

    def check(self, item: FallbackJoinPathTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathTemplateRequiredLabelRule:
    message: str

    def check(self, item: FallbackJoinPathTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackJoinPathTemplateTitleLengthRule:
    max_length: int

    def check(self, item: FallbackJoinPathTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackJoinPathTemplateCodePrefixRule:
    prefix: str

    def check(self, item: FallbackJoinPathTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackJoinPathTemplateValidator:
    """Runs every rule of a fallback join path template."""

    rules: list[FallbackJoinPathTemplateRule]

    def validate(self, item: FallbackJoinPathTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackJoinPathTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackJoinPathTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_join_path_template_validator() -> FallbackJoinPathTemplateValidator:
    return FallbackJoinPathTemplateValidator(
        rules=[FallbackJoinPathTemplateBytesScannedRangeRule(min=80, max=120), FallbackJoinPathTemplateRequiredTitleRule(message="fallback join path template needs an entry"), FallbackJoinPathTemplateRequiredLabelRule(message="fallback join path template needs an entry"), FallbackJoinPathTemplateTitleLengthRule(max_length=64), FallbackJoinPathTemplateCodePrefixRule(prefix="X")],
    )


class FallbackJoinPathTemplateStore(Protocol):
    """Keeps fallback join path templates by code."""

    def find(self, code: str) -> FallbackJoinPathTemplate | None: ...

    def save(self, item: FallbackJoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackJoinPathTemplate]: ...


@dataclass
class MemoryFallbackJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackJoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> FallbackJoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackJoinPathTemplate) -> None:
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

    def list(self) -> list[FallbackJoinPathTemplate]:
        out: list[FallbackJoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_join_path_template_store() -> FallbackJoinPathTemplateStore:
    return MemoryFallbackJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedFallbackJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackJoinPathTemplateStore
    entries: dict[str, FallbackJoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackJoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackJoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackJoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackJoinPathTemplate]:
        return self.inner.list()


def new_cached_fallback_join_path_template_store(
    inner: MemoryFallbackJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> FallbackJoinPathTemplateStore:
    return CachedFallbackJoinPathTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackJoinPathTemplateQuery:
    """Selects fallback join path templates. Empty fields match all."""

    segment: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackJoinPathTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackJoinPathTemplate]) -> list[FallbackJoinPathTemplate]:
        matched: list[FallbackJoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_join_path_templates(
    store: FallbackJoinPathTemplateStore,
    query: FallbackJoinPathTemplateQuery,
) -> list[FallbackJoinPathTemplate]:
    return query.apply(store.list())


@dataclass
class FallbackJoinPathTemplateView:
    """How screens and exports show a fallback join path template."""

    code: str
    title: str
    label: str
    partition: str
    freshness_hours: str
    bytes_scanned: str
    checksum_text: str
    segment_text: str
    model_id: str
    timezone: str
    status_label: str


def to_fallback_join_path_template_view(item: FallbackJoinPathTemplate) -> FallbackJoinPathTemplateView:
    return FallbackJoinPathTemplateView(
        code=truncate(item.code, 80),
        title=item.title,
        label=item.label,
        partition=item.partition,
        freshness_hours=str(item.freshness_hours),
        bytes_scanned=str(item.bytes_scanned),
        checksum_text=item.checksum,
        segment_text=truncate(item.segment, 40),
        model_id=item.model_id,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_join_path_template_views(
    items: list[FallbackJoinPathTemplate],
) -> list[FallbackJoinPathTemplateView]:
    views: list[FallbackJoinPathTemplateView] = []
    for item in items:
        views.append(to_fallback_join_path_template_view(item))
    return views


def sum_fallback_join_path_template_view(view: FallbackJoinPathTemplateView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_freshness_hours) + float(parsed_bytes_scanned)


@dataclass
class FallbackJoinPathTemplateWorkflow:
    """Moves fallback join path templates through their life cycle and keeps a journal of what it did."""

    store: FallbackJoinPathTemplateStore
    validator: FallbackJoinPathTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback join path template {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackJoinPathTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback join path template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackJoinPathTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_fallback_join_path_template_workflow(
    store: FallbackJoinPathTemplateStore,
    clock: Clock,
) -> FallbackJoinPathTemplateWorkflow:
    return FallbackJoinPathTemplateWorkflow(
        store=store,
        validator=default_fallback_join_path_template_validator(),
        clock=clock,
        journal=[],
    )


def fallback_join_path_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57029.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57029.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_join_path_template(score: float) -> str:
    """Names the band a fallback join path template score falls in."""
    if score < 1.7:
        return "medium"
    if score < 30.8:
        return "watch"
    if score < 45.3:
        return "high"
    if score < 57.0:
        return "ok"
    return "elevated"


def summarize_pending_cache_entry_manifests_for_template(
    items: list[PendingCacheEntryManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_join_path_templates_from_manifest(
    items: list[PendingCacheEntryManifest],
) -> list[FallbackJoinPathTemplate]:
    out: list[FallbackJoinPathTemplate] = []
    for item in items:
        derived = new_fallback_join_path_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_join_path_template(item: FallbackJoinPathTemplate) -> float:
    return tiered_cache_entry_schedule_weight(9, True)
