"""Fallback feature view manifests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackFeatureViewManifestStatus(StrEnum):
    """Where a fallback feature view manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackFeatureViewManifest:
    """A fallback feature view manifest. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    external_ref: str
    retries: int
    status: FallbackFeatureViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackFeatureViewManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackFeatureViewManifestStatus) -> bool:
        match self.status:
            case FallbackFeatureViewManifestStatus.OPEN:
                return next_ == FallbackFeatureViewManifestStatus.RESOLVED
            case FallbackFeatureViewManifestStatus.IN_REVIEW:
                match next_:
                    case FallbackFeatureViewManifestStatus.ARCHIVED:
                        return True
                return False
            case FallbackFeatureViewManifestStatus.RESOLVED:
                return next_ == FallbackFeatureViewManifestStatus.REOPENED or next_ == FallbackFeatureViewManifestStatus.ARCHIVED
            case FallbackFeatureViewManifestStatus.REOPENED:
                return next_ == FallbackFeatureViewManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackFeatureViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback feature view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback feature view manifest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> FallbackFeatureViewManifest:
        return FallbackFeatureViewManifest(
            code=self.code,
            title=self.title,
            region=self.region,
            external_ref=self.external_ref,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_feature_view_manifest(code: str, title: str) -> FallbackFeatureViewManifest:
    """Starts a fallback feature view manifest in status open."""
    return FallbackFeatureViewManifest(
        code=code,
        title=title,
        region="",
        external_ref="",
        retries=0,
        status=FallbackFeatureViewManifestStatus.OPEN,
    )


class FallbackFeatureViewManifestRule(Protocol):
    """A rule a fallback feature view manifest must pass. Check returns its problems, or none."""

    def check(self, item: FallbackFeatureViewManifest) -> list[str]: ...


@dataclass
class FallbackFeatureViewManifestRegionLengthRule:
    max_length: int

    def check(self, item: FallbackFeatureViewManifest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackFeatureViewManifestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackFeatureViewManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackFeatureViewManifestExternalRefLengthRule:
    max_length: int

    def check(self, item: FallbackFeatureViewManifest) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackFeatureViewManifestRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackFeatureViewManifest) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackFeatureViewManifestValidator:
    """Runs every rule of a fallback feature view manifest."""

    rules: list[FallbackFeatureViewManifestRule]

    def validate(self, item: FallbackFeatureViewManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackFeatureViewManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackFeatureViewManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_feature_view_manifest_validator() -> FallbackFeatureViewManifestValidator:
    return FallbackFeatureViewManifestValidator(
        rules=[FallbackFeatureViewManifestRegionLengthRule(max_length=86400), FallbackFeatureViewManifestCodePrefixRule(prefix="X"), FallbackFeatureViewManifestExternalRefLengthRule(max_length=32), FallbackFeatureViewManifestRetriesRangeRule(min=1000, max=86400)],
    )


class FallbackFeatureViewManifestStore(Protocol):
    """Keeps fallback feature view manifests by code."""

    def find(self, code: str) -> FallbackFeatureViewManifest | None: ...

    def save(self, item: FallbackFeatureViewManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackFeatureViewManifest]: ...


@dataclass
class MemoryFallbackFeatureViewManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackFeatureViewManifest]
    order: list[str]

    def find(self, code: str) -> FallbackFeatureViewManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackFeatureViewManifest) -> None:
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

    def list(self) -> list[FallbackFeatureViewManifest]:
        out: list[FallbackFeatureViewManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_feature_view_manifest_store() -> FallbackFeatureViewManifestStore:
    return MemoryFallbackFeatureViewManifestStore(items={}, order=[])


@dataclass
class CachedFallbackFeatureViewManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackFeatureViewManifestStore
    entries: dict[str, FallbackFeatureViewManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackFeatureViewManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackFeatureViewManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackFeatureViewManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackFeatureViewManifest]:
        return self.inner.list()


def new_cached_fallback_feature_view_manifest_store(
    inner: MemoryFallbackFeatureViewManifestStore,
    ttl: int,
    clock: Clock,
) -> FallbackFeatureViewManifestStore:
    return CachedFallbackFeatureViewManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackFeatureViewManifestQuery:
    """Selects fallback feature view manifests. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackFeatureViewManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackFeatureViewManifest]) -> list[FallbackFeatureViewManifest]:
        matched: list[FallbackFeatureViewManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_feature_view_manifests(
    store: FallbackFeatureViewManifestStore,
    query: FallbackFeatureViewManifestQuery,
) -> list[FallbackFeatureViewManifest]:
    return query.apply(store.list())


@dataclass
class FallbackFeatureViewManifestReport:
    """Totals of fallback feature view manifests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_fallback_feature_view_manifest_report(
    title: str,
    items: list[FallbackFeatureViewManifest],
    clock: Clock,
) -> FallbackFeatureViewManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackFeatureViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackFeatureViewManifestService:
    """Moves fallback feature view manifests through their life cycle and keeps a journal of what it did."""

    store: FallbackFeatureViewManifestStore
    validator: FallbackFeatureViewManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackFeatureViewManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackFeatureViewManifestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_fallback_feature_view_manifest_service(
    store: FallbackFeatureViewManifestStore,
    clock: Clock,
) -> FallbackFeatureViewManifestService:
    return FallbackFeatureViewManifestService(
        store=store,
        validator=default_fallback_feature_view_manifest_validator(),
        clock=clock,
        journal=[],
    )


def normalize_fallback_feature_view_manifest_code(code: str) -> str:
    """Puts a fallback feature view manifest code in its canonical FFVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FFVM-"):
        return clean
    return f"FFVM-{clean.replace(' ', '-')}"


def merge_fallback_feature_view_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_feature_view_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def fallback_feature_view_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
