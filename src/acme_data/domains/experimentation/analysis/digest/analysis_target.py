"""Analysis targets: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.manifests.variant_manifest import (
    VariantManifest,
    variant_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisTargetStatus(StrEnum):
    """Where a analysis target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisTarget:
    """A analysis target. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    attributes: dict[str, str]
    owner_id: str
    threshold: float
    segment: str
    batch_size: int
    attempts: int
    status: AnalysisTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisTargetStatus) -> bool:
        match self.status:
            case AnalysisTargetStatus.CREATED:
                match next_:
                    case AnalysisTargetStatus.VALIDATED:
                        return True
                return False
            case AnalysisTargetStatus.VALIDATED:
                match next_:
                    case AnalysisTargetStatus.PUBLISHED:
                        return True
                return False
            case AnalysisTargetStatus.PUBLISHED:
                return next_ == AnalysisTargetStatus.RETIRED
        return False

    def move_to(self, next_: AnalysisTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.batch_size) - self.threshold, 2)

    def copy(self) -> AnalysisTarget:
        return AnalysisTarget(
            code=self.code,
            title=self.title,
            source=self.source,
            attributes=self.attributes,
            owner_id=self.owner_id,
            threshold=self.threshold,
            segment=self.segment,
            batch_size=self.batch_size,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_analysis_target(code: str, title: str) -> AnalysisTarget:
    """Starts a analysis target in status created."""
    return AnalysisTarget(
        code=code,
        title=title,
        source="",
        attributes={},
        owner_id="",
        threshold=0.0,
        segment="",
        batch_size=0,
        attempts=0,
        status=AnalysisTargetStatus.CREATED,
    )


class AnalysisTargetRule(Protocol):
    """A rule a analysis target must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisTarget) -> list[str]: ...


@dataclass
class AnalysisTargetRequiredOwnerIdRule:
    message: str

    def check(self, item: AnalysisTarget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisTargetOwnerIdLengthRule:
    max_length: int

    def check(self, item: AnalysisTarget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisTargetBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisTarget) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class AnalysisTargetThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisTarget) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisTargetValidator:
    """Runs every rule of a analysis target."""

    rules: list[AnalysisTargetRule]

    def validate(self, item: AnalysisTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_target_validator() -> AnalysisTargetValidator:
    return AnalysisTargetValidator(
        rules=[AnalysisTargetRequiredOwnerIdRule(message="analysis target needs an entry"), AnalysisTargetOwnerIdLengthRule(max_length=86400), AnalysisTargetBatchSizeRangeRule(min=1000, max=3600), AnalysisTargetAllowedCodeRule(allowed=["scheduled"]), AnalysisTargetThresholdRangeRule(min=6.6, max=4008.0)],
    )


class AnalysisTargetStore(Protocol):
    """Keeps analysis targets by code."""

    def find(self, code: str) -> AnalysisTarget | None: ...

    def save(self, item: AnalysisTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisTarget]: ...


@dataclass
class MemoryAnalysisTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisTarget]
    order: list[str]

    def find(self, code: str) -> AnalysisTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisTarget) -> None:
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

    def list(self) -> list[AnalysisTarget]:
        out: list[AnalysisTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_target_store() -> AnalysisTargetStore:
    return MemoryAnalysisTargetStore(items={}, order=[])


@dataclass
class CachedAnalysisTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisTargetStore
    entries: dict[str, AnalysisTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisTarget]:
        return self.inner.list()


def new_cached_analysis_target_store(
    inner: MemoryAnalysisTargetStore,
    ttl: int,
    clock: Clock,
) -> AnalysisTargetStore:
    return CachedAnalysisTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisTargetQuery:
    """Selects analysis targets. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisTarget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisTarget]) -> list[AnalysisTarget]:
        matched: list[AnalysisTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_targets(store: AnalysisTargetStore, query: AnalysisTargetQuery) -> list[AnalysisTarget]:
    return query.apply(store.list())


@dataclass
class AnalysisTargetView:
    """How screens and exports show a analysis target."""

    code_text: str
    title: str
    source: str
    owner_id: str
    threshold: str
    segment: str
    batch_size: str
    attempts_text: str
    status_label: str


def to_analysis_target_view(item: AnalysisTarget) -> AnalysisTargetView:
    return AnalysisTargetView(
        code_text=truncate(item.code, 40),
        title=item.title,
        source=truncate(item.source, 120),
        owner_id=truncate(item.owner_id, 40),
        threshold=format(item.threshold, ".2f"),
        segment=truncate(item.segment, 40),
        batch_size=str(item.batch_size),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_target_views(items: list[AnalysisTarget]) -> list[AnalysisTargetView]:
    views: list[AnalysisTargetView] = []
    for item in items:
        views.append(to_analysis_target_view(item))
    return views


def sum_analysis_target_view(view: AnalysisTargetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts_text)
    return parsed_threshold + float(parsed_batch_size) + float(parsed_attempts)


@dataclass
class AnalysisTargetReport:
    """Totals of analysis targets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_analysis_target_report(title: str, items: list[AnalysisTarget], clock: Clock) -> AnalysisTargetReport:
    groups: dict[str, list[AnalysisTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return AnalysisTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisTargetDesk:
    """Moves analysis targets through their life cycle and keeps a journal of what it did."""

    store: AnalysisTargetStore
    validator: AnalysisTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis target {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_analysis_target_desk(store: AnalysisTargetStore, clock: Clock) -> AnalysisTargetDesk:
    return AnalysisTargetDesk(store=store, validator=default_analysis_target_validator(), clock=clock, journal=[])


def analysis_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_analysis_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_analysis_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def analysis_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_variant_manifests_for_target(items: list[VariantManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_analysis_targets_from_manifest(items: list[VariantManifest]) -> list[AnalysisTarget]:
    out: list[AnalysisTarget] = []
    for item in items:
        derived = new_analysis_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_analysis_target(item: AnalysisTarget) -> float:
    return variant_manifest_weight(5, True)
