"""Legacy analysis manifests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyAnalysisManifestStatus(StrEnum):
    """Where a legacy analysis manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyAnalysisManifest:
    """A legacy analysis manifest. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    partition: str
    ends_at: int
    archived: bool
    threshold: float
    minimum: float
    ratio: float
    row_count: int
    description: str
    status: LegacyAnalysisManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAnalysisManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyAnalysisManifestStatus) -> bool:
        match self.status:
            case LegacyAnalysisManifestStatus.NEW:
                match next_:
                    case LegacyAnalysisManifestStatus.QUEUED | LegacyAnalysisManifestStatus.DONE:
                        return True
                return False
            case LegacyAnalysisManifestStatus.QUEUED:
                return next_ == LegacyAnalysisManifestStatus.RUNNING
            case LegacyAnalysisManifestStatus.RUNNING:
                return next_ == LegacyAnalysisManifestStatus.DONE or next_ == LegacyAnalysisManifestStatus.FAILED
            case LegacyAnalysisManifestStatus.DONE:
                match next_:
                    case LegacyAnalysisManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAnalysisManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy analysis manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.threshold + float(self.row_count), 2)

    def copy(self) -> LegacyAnalysisManifest:
        return LegacyAnalysisManifest(
            code=self.code,
            name=self.name,
            category=self.category,
            partition=self.partition,
            ends_at=self.ends_at,
            archived=self.archived,
            threshold=self.threshold,
            minimum=self.minimum,
            ratio=self.ratio,
            row_count=self.row_count,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_analysis_manifest(code: str, name: str) -> LegacyAnalysisManifest:
    """Starts a legacy analysis manifest in status new."""
    return LegacyAnalysisManifest(
        code=code,
        name=name,
        category="",
        partition="",
        ends_at=0,
        archived=False,
        threshold=0.0,
        minimum=0.0,
        ratio=0.0,
        row_count=0,
        description="",
        status=LegacyAnalysisManifestStatus.NEW,
    )


class LegacyAnalysisManifestRule(Protocol):
    """A rule a legacy analysis manifest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAnalysisManifest) -> list[str]: ...


@dataclass
class LegacyAnalysisManifestAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: LegacyAnalysisManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is not allowed"]
        return []


@dataclass
class LegacyAnalysisManifestCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAnalysisManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAnalysisManifestCodePrefixRule:
    prefix: str

    def check(self, item: LegacyAnalysisManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyAnalysisManifestValidator:
    """Runs every rule of a legacy analysis manifest."""

    rules: list[LegacyAnalysisManifestRule]

    def validate(self, item: LegacyAnalysisManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyAnalysisManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAnalysisManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_analysis_manifest_validator() -> LegacyAnalysisManifestValidator:
    return LegacyAnalysisManifestValidator(
        rules=[LegacyAnalysisManifestAllowedPartitionRule(allowed=["lenient", "global"]), LegacyAnalysisManifestCodeLengthRule(max_length=1000), LegacyAnalysisManifestCodePrefixRule(prefix="Q")],
    )


class LegacyAnalysisManifestStore(Protocol):
    """Keeps legacy analysis manifests by code."""

    def find(self, code: str) -> LegacyAnalysisManifest | None: ...

    def save(self, item: LegacyAnalysisManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAnalysisManifest]: ...


@dataclass
class MemoryLegacyAnalysisManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAnalysisManifest]
    order: list[str]

    def find(self, code: str) -> LegacyAnalysisManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAnalysisManifest) -> None:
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

    def list(self) -> list[LegacyAnalysisManifest]:
        out: list[LegacyAnalysisManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_analysis_manifest_store() -> LegacyAnalysisManifestStore:
    return MemoryLegacyAnalysisManifestStore(items={}, order=[])


@dataclass
class CachedLegacyAnalysisManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAnalysisManifestStore
    entries: dict[str, LegacyAnalysisManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAnalysisManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAnalysisManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAnalysisManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAnalysisManifest]:
        return self.inner.list()


def new_cached_legacy_analysis_manifest_store(
    inner: MemoryLegacyAnalysisManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyAnalysisManifestStore:
    return CachedLegacyAnalysisManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyAnalysisManifestQuery:
    """Selects legacy analysis manifests. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAnalysisManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAnalysisManifest]) -> list[LegacyAnalysisManifest]:
        matched: list[LegacyAnalysisManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_analysis_manifests(
    store: LegacyAnalysisManifestStore,
    query: LegacyAnalysisManifestQuery,
) -> list[LegacyAnalysisManifest]:
    return query.apply(store.list())


@dataclass
class LegacyAnalysisManifestView:
    """How screens and exports show a legacy analysis manifest."""

    code: str
    name: str
    category: str
    partition: str
    ends_at_text: str
    archived: str
    threshold: str
    minimum: str
    ratio: str
    row_count: str
    description: str
    status_label: str


def to_legacy_analysis_manifest_view(item: LegacyAnalysisManifest) -> LegacyAnalysisManifestView:
    return LegacyAnalysisManifestView(
        code=truncate(item.code, 64),
        name=item.name,
        category=item.category,
        partition=item.partition,
        ends_at_text=str(item.ends_at),
        archived=f"{item.archived}",
        threshold=format(item.threshold, ".2f"),
        minimum=format(item.minimum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        row_count=str(item.row_count),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_analysis_manifest_views(items: list[LegacyAnalysisManifest]) -> list[LegacyAnalysisManifestView]:
    views: list[LegacyAnalysisManifestView] = []
    for item in items:
        views.append(to_legacy_analysis_manifest_view(item))
    return views


def sum_legacy_analysis_manifest_view(view: LegacyAnalysisManifestView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_threshold = float(view.threshold)
    parsed_minimum = float(view.minimum)
    return float(parsed_ends_at) + parsed_threshold + parsed_minimum


@dataclass
class LegacyAnalysisManifestReport:
    """Totals of legacy analysis manifests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_analysis_manifest_report(
    title: str,
    items: list[LegacyAnalysisManifest],
    clock: Clock,
) -> LegacyAnalysisManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAnalysisManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyAnalysisManifestManager:
    """Moves legacy analysis manifests through their life cycle and keeps a journal of what it did."""

    store: LegacyAnalysisManifestStore
    validator: LegacyAnalysisManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy analysis manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyAnalysisManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy analysis manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyAnalysisManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_analysis_manifest_manager(
    store: LegacyAnalysisManifestStore,
    clock: Clock,
) -> LegacyAnalysisManifestManager:
    return LegacyAnalysisManifestManager(
        store=store,
        validator=default_legacy_analysis_manifest_validator(),
        clock=clock,
        journal=[],
    )


def legacy_analysis_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57621.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57621.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_analysis_manifest_code(code: str) -> str:
    """Puts a legacy analysis manifest code in its canonical LAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LAM-"):
        return clean
    return f"LAM-{clean.replace(' ', '-')}"


def probe_legacy_analysis_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-analysis-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_analysis_manifest(score: float) -> str:
    """Names the band a legacy analysis manifest score falls in."""
    if score < 10.1:
        return "critical"
    if score < 43.4:
        return "high"
    if score < 78.3:
        return "minimal"
    if score < 93.5:
        return "ok"
    return "watch"
