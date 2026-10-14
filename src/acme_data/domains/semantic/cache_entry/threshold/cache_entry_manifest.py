"""Cache entry manifests: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.rule.query_plan_agreement import (
    QueryPlanAgreement,
    classify_query_plan_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryManifestStatus(StrEnum):
    """Where a cache entry manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryManifest:
    """A cache entry manifest as the cache entry team keeps it."""

    code: str
    name: str
    checksum: str
    created_at: int
    summary: str
    status: CacheEntryManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryManifestStatus) -> bool:
        match self.status:
            case CacheEntryManifestStatus.CREATED:
                return next_ == CacheEntryManifestStatus.RETIRED
            case CacheEntryManifestStatus.VALIDATED:
                return next_ == CacheEntryManifestStatus.PUBLISHED
            case CacheEntryManifestStatus.PUBLISHED:
                match next_:
                    case CacheEntryManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> CacheEntryManifest:
        return CacheEntryManifest(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            created_at=self.created_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_manifest(code: str, name: str) -> CacheEntryManifest:
    """Starts a cache entry manifest in status created."""
    return CacheEntryManifest(
        code=code,
        name=name,
        checksum="",
        created_at=0,
        summary="",
        status=CacheEntryManifestStatus.CREATED,
    )


class CacheEntryManifestRule(Protocol):
    """A rule a cache entry manifest must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryManifest) -> list[str]: ...


@dataclass
class CacheEntryManifestRequiredSummaryRule:
    message: str

    def check(self, item: CacheEntryManifest) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryManifestSummaryLengthRule:
    max_length: int

    def check(self, item: CacheEntryManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryManifestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryManifest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryManifestCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryManifestAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: CacheEntryManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class CacheEntryManifestChecksumLengthRule:
    max_length: int

    def check(self, item: CacheEntryManifest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryManifestValidator:
    """Runs every rule of a cache entry manifest."""

    rules: list[CacheEntryManifestRule]

    def validate(self, item: CacheEntryManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_manifest_validator() -> CacheEntryManifestValidator:
    return CacheEntryManifestValidator(
        rules=[CacheEntryManifestRequiredSummaryRule(message="cache entry manifest needs a value"), CacheEntryManifestSummaryLengthRule(max_length=80), CacheEntryManifestCreatedAtRangeRule(min=120, max=3600), CacheEntryManifestCodeLengthRule(max_length=80), CacheEntryManifestAllowedChecksumRule(allowed=["default", "adaptive"]), CacheEntryManifestChecksumLengthRule(max_length=3600)],
    )


class CacheEntryManifestStore(Protocol):
    """Keeps cache entry manifests by code."""

    def find(self, code: str) -> CacheEntryManifest | None: ...

    def save(self, item: CacheEntryManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryManifest]: ...


@dataclass
class MemoryCacheEntryManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryManifest]
    order: list[str]

    def find(self, code: str) -> CacheEntryManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryManifest) -> None:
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

    def list(self) -> list[CacheEntryManifest]:
        out: list[CacheEntryManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_manifest_store() -> CacheEntryManifestStore:
    return MemoryCacheEntryManifestStore(items={}, order=[])


@dataclass
class CachedCacheEntryManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryManifestStore
    entries: dict[str, CacheEntryManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryManifest]:
        return self.inner.list()


def new_cached_cache_entry_manifest_store(
    inner: MemoryCacheEntryManifestStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryManifestStore:
    return CachedCacheEntryManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryManifestQuery:
    """Selects cache entry manifests. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryManifest]) -> list[CacheEntryManifest]:
        matched: list[CacheEntryManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_manifests(
    store: CacheEntryManifestStore,
    query: CacheEntryManifestQuery,
) -> list[CacheEntryManifest]:
    return query.apply(store.list())


class CacheEntryManifestModifier(Protocol):
    """One step of the cache entry manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryManifest, value: float) -> float: ...


@dataclass
class NameCacheEntryManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CacheEntryManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCacheEntryManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryManifestEngine:
    """Runs the cache entry manifest steps in order and keeps a trace of each."""

    steps: list[CacheEntryManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryManifest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_manifest_engine(flags: Registry) -> CacheEntryManifestEngine:
    return CacheEntryManifestEngine(
        steps=[NameCacheEntryManifestAdjuster(factors={"online": 0.89, "south": 1.25, "west": 0.81}), FlaggedCacheEntryManifestAdjuster(flags=flags, flag="cache-entry-manifest-lenient", percent=-4.1), CapCacheEntryManifestAdjuster(cap=46595.0)],
        trace=[],
        floor=4.2,
        ceiling=52730.6,
    )


@dataclass
class CacheEntryManifestView:
    """How screens and exports show a cache entry manifest."""

    code: str
    name: str
    checksum_text: str
    created_at: str
    summary: str
    status_label: str


def to_cache_entry_manifest_view(item: CacheEntryManifest) -> CacheEntryManifestView:
    return CacheEntryManifestView(
        code=item.code,
        name=truncate(item.name, 80),
        checksum_text=item.checksum,
        created_at=str(item.created_at),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_manifest_views(items: list[CacheEntryManifest]) -> list[CacheEntryManifestView]:
    views: list[CacheEntryManifestView] = []
    for item in items:
        views.append(to_cache_entry_manifest_view(item))
    return views


def sum_cache_entry_manifest_view(view: CacheEntryManifestView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class CacheEntryManifestReport:
    """Totals of cache entry manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_cache_entry_manifest_report(
    title: str,
    items: list[CacheEntryManifest],
    clock: Clock,
) -> CacheEntryManifestReport:
    groups: dict[str, list[CacheEntryManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryManifestCoordinator:
    """Moves cache entry manifests through their life cycle and keeps a journal of what it did."""

    store: CacheEntryManifestStore
    validator: CacheEntryManifestValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry manifest {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_manifest_coordinator(
    store: CacheEntryManifestStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryManifestCoordinator:
    return CacheEntryManifestCoordinator(
        store=store,
        validator=default_cache_entry_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_manifest_engine(flags),
    )


def probe_cache_entry_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cache_entry_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cache_entry_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_cache_entry_manifest_code(code: str) -> str:
    """Puts a cache entry manifest code in its canonical CEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEM-"):
        return clean
    return f"CEM-{clean.replace(' ', '-')}"


def summarize_query_plan_agreements_for_manifest(items: list[QueryPlanAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cache_entry_manifests_from_agreement(items: list[QueryPlanAgreement]) -> list[CacheEntryManifest]:
    out: list[CacheEntryManifest] = []
    for item in items:
        derived = new_cache_entry_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_cache_entry_manifest(item: CacheEntryManifest) -> str:
    return classify_query_plan_agreement(item.measured_value())
