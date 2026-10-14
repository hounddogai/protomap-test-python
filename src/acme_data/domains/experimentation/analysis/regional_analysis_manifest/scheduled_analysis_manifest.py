"""Scheduled analysis manifests: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.record_item.guardrail_summary import (
    GuardrailSummary,
    classify_guardrail_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledAnalysisManifestStatus(StrEnum):
    """Where a scheduled analysis manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAnalysisManifest:
    """One scheduled analysis manifest, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    source: str
    channel: str
    minimum: float
    discount: float
    status: ScheduledAnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisManifestStatus) -> bool:
        match self.status:
            case ScheduledAnalysisManifestStatus.REQUESTED:
                match next_:
                    case ScheduledAnalysisManifestStatus.REVOKED:
                        return True
                return False
            case ScheduledAnalysisManifestStatus.GRANTED:
                match next_:
                    case ScheduledAnalysisManifestStatus.REVOKED:
                        return True
                return False
            case ScheduledAnalysisManifestStatus.REVOKED:
                match next_:
                    case ScheduledAnalysisManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled analysis manifest'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.minimum + self.discount, 2)

    def copy(self) -> ScheduledAnalysisManifest:
        return ScheduledAnalysisManifest(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            source=self.source,
            channel=self.channel,
            minimum=self.minimum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_analysis_manifest(code: str, name: str) -> ScheduledAnalysisManifest:
    """Starts a scheduled analysis manifest in status requested."""
    return ScheduledAnalysisManifest(
        code=code,
        name=name,
        owner_id="",
        source="",
        channel="",
        minimum=0.0,
        discount=0.0,
        status=ScheduledAnalysisManifestStatus.REQUESTED,
    )


class ScheduledAnalysisManifestRule(Protocol):
    """A rule a scheduled analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisManifest) -> list[str]: ...


@dataclass
class ScheduledAnalysisManifestNameLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisManifestSourceLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisManifest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisManifestRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduledAnalysisManifest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisManifestValidator:
    """Runs every rule of a scheduled analysis manifest."""

    rules: list[ScheduledAnalysisManifestRule]

    def validate(self, item: ScheduledAnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledAnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_manifest_validator() -> ScheduledAnalysisManifestValidator:
    return ScheduledAnalysisManifestValidator(
        rules=[ScheduledAnalysisManifestNameLengthRule(max_length=120), ScheduledAnalysisManifestSourceLengthRule(max_length=3600), ScheduledAnalysisManifestRequiredOwnerIdRule(message="scheduled analysis manifest needs an entry")],
    )


class ScheduledAnalysisManifestStore(Protocol):
    """Keeps scheduled analysis manifests by code."""

    def find(self, code: str) -> ScheduledAnalysisManifest | None: ...

    def save(self, item: ScheduledAnalysisManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAnalysisManifest]: ...


@dataclass
class MemoryScheduledAnalysisManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAnalysisManifest]
    order: list[str]

    def find(self, code: str) -> ScheduledAnalysisManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAnalysisManifest) -> None:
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

    def list(self) -> list[ScheduledAnalysisManifest]:
        out: list[ScheduledAnalysisManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_analysis_manifest_store() -> ScheduledAnalysisManifestStore:
    return MemoryScheduledAnalysisManifestStore(items={}, order=[])


@dataclass
class CachedScheduledAnalysisManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAnalysisManifestStore
    entries: dict[str, ScheduledAnalysisManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAnalysisManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAnalysisManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAnalysisManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAnalysisManifest]:
        return self.inner.list()


def new_cached_scheduled_analysis_manifest_store(
    inner: MemoryScheduledAnalysisManifestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAnalysisManifestStore:
    return CachedScheduledAnalysisManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAnalysisManifestQuery:
    """Selects scheduled analysis manifests. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAnalysisManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAnalysisManifest]) -> list[ScheduledAnalysisManifest]:
        matched: list[ScheduledAnalysisManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_analysis_manifests(
    store: ScheduledAnalysisManifestStore,
    query: ScheduledAnalysisManifestQuery,
) -> list[ScheduledAnalysisManifest]:
    return query.apply(store.list())


@dataclass
class ScheduledAnalysisManifestView:
    """How screens and exports show a scheduled analysis manifest."""

    code: str
    name_text: str
    owner_id: str
    source_text: str
    channel: str
    minimum: str
    discount: str
    status_label: str


def to_scheduled_analysis_manifest_view(item: ScheduledAnalysisManifest) -> ScheduledAnalysisManifestView:
    return ScheduledAnalysisManifestView(
        code=item.code,
        name_text=item.name,
        owner_id=item.owner_id,
        source_text=item.source,
        channel=truncate(item.channel, 64),
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_analysis_manifest_views(
    items: list[ScheduledAnalysisManifest],
) -> list[ScheduledAnalysisManifestView]:
    views: list[ScheduledAnalysisManifestView] = []
    for item in items:
        views.append(to_scheduled_analysis_manifest_view(item))
    return views


def sum_scheduled_analysis_manifest_view(view: ScheduledAnalysisManifestView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    return parsed_minimum + parsed_discount


def merge_scheduled_analysis_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_analysis_manifest(score: float) -> str:
    """Names the band a scheduled analysis manifest score falls in."""
    if score < 19.9:
        return "critical"
    if score < 59.0:
        return "minimal"
    return "elevated"


def scheduled_analysis_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_guardrail_summaries_for_manifest(items: list[GuardrailSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_scheduled_analysis_manifests_from_summary(
    items: list[GuardrailSummary],
) -> list[ScheduledAnalysisManifest]:
    out: list[ScheduledAnalysisManifest] = []
    for item in items:
        derived = new_scheduled_analysis_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_analysis_manifest(item: ScheduledAnalysisManifest) -> str:
    return classify_guardrail_summary(item.adjusted_load())
