"""Tiered cache entry manifests: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_threshold.lenient_view_summary import LenientViewSummary
from acme_data.domains.semantic.view.view_threshold.tiered_view_threshold import tiered_view_threshold_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCacheEntryManifestStatus(StrEnum):
    """Where a tiered cache entry manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredCacheEntryManifest:
    """One tiered cache entry manifest, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    rate: float
    owner_id: str
    status: TieredCacheEntryManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCacheEntryManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredCacheEntryManifestStatus) -> bool:
        match self.status:
            case TieredCacheEntryManifestStatus.PROPOSED:
                match next_:
                    case TieredCacheEntryManifestStatus.WITHDRAWN:
                        return True
                return False
            case TieredCacheEntryManifestStatus.APPROVED:
                match next_:
                    case TieredCacheEntryManifestStatus.REJECTED | TieredCacheEntryManifestStatus.WITHDRAWN:
                        return True
                return False
            case TieredCacheEntryManifestStatus.REJECTED:
                return next_ == TieredCacheEntryManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredCacheEntryManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cache entry manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> TieredCacheEntryManifest:
        return TieredCacheEntryManifest(
            code=self.code,
            label=self.label,
            approved=self.approved,
            rate=self.rate,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_cache_entry_manifest(code: str, label: str) -> TieredCacheEntryManifest:
    """Starts a tiered cache entry manifest in status proposed."""
    return TieredCacheEntryManifest(
        code=code,
        label=label,
        approved=False,
        rate=0.0,
        owner_id="",
        status=TieredCacheEntryManifestStatus.PROPOSED,
    )


class TieredCacheEntryManifestRule(Protocol):
    """A rule a tiered cache entry manifest must pass. Check returns its problems, or none."""

    def check(self, item: TieredCacheEntryManifest) -> list[str]: ...


@dataclass
class TieredCacheEntryManifestCodeLengthRule:
    max_length: int

    def check(self, item: TieredCacheEntryManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCacheEntryManifestRequiredLabelRule:
    message: str

    def check(self, item: TieredCacheEntryManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCacheEntryManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredCacheEntryManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCacheEntryManifestRequiredCodeRule:
    message: str

    def check(self, item: TieredCacheEntryManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCacheEntryManifestValidator:
    """Runs every rule of a tiered cache entry manifest."""

    rules: list[TieredCacheEntryManifestRule]

    def validate(self, item: TieredCacheEntryManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCacheEntryManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCacheEntryManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cache_entry_manifest_validator() -> TieredCacheEntryManifestValidator:
    return TieredCacheEntryManifestValidator(
        rules=[TieredCacheEntryManifestCodeLengthRule(max_length=64), TieredCacheEntryManifestRequiredLabelRule(message="tiered cache entry manifest needs a value"), TieredCacheEntryManifestOwnerIdLengthRule(max_length=32), TieredCacheEntryManifestRequiredCodeRule(message="tiered cache entry manifest needs this field")],
    )


class TieredCacheEntryManifestStore(Protocol):
    """Keeps tiered cache entry manifests by code."""

    def find(self, code: str) -> TieredCacheEntryManifest | None: ...

    def save(self, item: TieredCacheEntryManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCacheEntryManifest]: ...


@dataclass
class MemoryTieredCacheEntryManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCacheEntryManifest]
    order: list[str]

    def find(self, code: str) -> TieredCacheEntryManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCacheEntryManifest) -> None:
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

    def list(self) -> list[TieredCacheEntryManifest]:
        out: list[TieredCacheEntryManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cache_entry_manifest_store() -> TieredCacheEntryManifestStore:
    return MemoryTieredCacheEntryManifestStore(items={}, order=[])


@dataclass
class CachedTieredCacheEntryManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCacheEntryManifestStore
    entries: dict[str, TieredCacheEntryManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCacheEntryManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCacheEntryManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCacheEntryManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCacheEntryManifest]:
        return self.inner.list()


def new_cached_tiered_cache_entry_manifest_store(
    inner: MemoryTieredCacheEntryManifestStore,
    ttl: int,
    clock: Clock,
) -> TieredCacheEntryManifestStore:
    return CachedTieredCacheEntryManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCacheEntryManifestQuery:
    """Selects tiered cache entry manifests. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCacheEntryManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCacheEntryManifest]) -> list[TieredCacheEntryManifest]:
        matched: list[TieredCacheEntryManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cache_entry_manifests(
    store: TieredCacheEntryManifestStore,
    query: TieredCacheEntryManifestQuery,
) -> list[TieredCacheEntryManifest]:
    return query.apply(store.list())


class TieredCacheEntryManifestModifier(Protocol):
    """One step of the tiered cache entry manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCacheEntryManifest, value: float) -> float: ...


@dataclass
class FlaggedTieredCacheEntryManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCacheEntryManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredCacheEntryManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCacheEntryManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredCacheEntryManifestRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredCacheEntryManifest, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RoundingTieredCacheEntryManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCacheEntryManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCacheEntryManifestEngine:
    """Runs the tiered cache entry manifest steps in order and keeps a trace of each."""

    steps: list[TieredCacheEntryManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredCacheEntryManifest) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCacheEntryManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_cache_entry_manifest_engine(flags: Registry) -> TieredCacheEntryManifestEngine:
    return TieredCacheEntryManifestEngine(
        steps=[FlaggedTieredCacheEntryManifestAdjuster(flags=flags, flag="tiered-cache-entry-manifest-weighted", percent=3.7), TieredTieredCacheEntryManifestAdjuster(bounds=[612.0, 3068.0, 3843.0], rates=[0.89, 1.16, 1.09]), TieredCacheEntryManifestRateOffsetAdjuster(weight=0.43), RoundingTieredCacheEntryManifestAdjuster(step=0.05)],
        trace=[],
        floor=1.1,
        ceiling=54434.6,
    )


@dataclass
class TieredCacheEntryManifestView:
    """How screens and exports show a tiered cache entry manifest."""

    code: str
    label: str
    approved_text: str
    rate_text: str
    owner_id: str
    status_label: str


def to_tiered_cache_entry_manifest_view(item: TieredCacheEntryManifest) -> TieredCacheEntryManifestView:
    return TieredCacheEntryManifestView(
        code=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        rate_text=format(item.rate, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cache_entry_manifest_views(
    items: list[TieredCacheEntryManifest],
) -> list[TieredCacheEntryManifestView]:
    views: list[TieredCacheEntryManifestView] = []
    for item in items:
        views.append(to_tiered_cache_entry_manifest_view(item))
    return views


def sum_tiered_cache_entry_manifest_view(view: TieredCacheEntryManifestView) -> float:
    parsed_rate = float(view.rate_text)
    return parsed_rate


@dataclass
class TieredCacheEntryManifestReport:
    """Totals of tiered cache entry manifests by label."""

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


def build_tiered_cache_entry_manifest_report(
    title: str,
    items: list[TieredCacheEntryManifest],
    clock: Clock,
) -> TieredCacheEntryManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredCacheEntryManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_cache_entry_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_cache_entry_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43087.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43087.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_view_summaries_for_manifest(items: list[LenientViewSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_tiered_cache_entry_manifests_from_summary(
    items: list[LenientViewSummary],
) -> list[TieredCacheEntryManifest]:
    out: list[TieredCacheEntryManifest] = []
    for item in items:
        derived = new_tiered_cache_entry_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_tiered_cache_entry_manifest(item: TieredCacheEntryManifest) -> float:
    return tiered_view_threshold_weight(9, True)
