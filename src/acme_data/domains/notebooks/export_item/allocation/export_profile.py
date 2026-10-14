"""Export profiles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportProfileStatus(StrEnum):
    """Where a export profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExportProfile:
    """A export profile. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    feature_name: str
    version: int
    title: str
    status: ExportProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExportProfileStatus) -> bool:
        match self.status:
            case ExportProfileStatus.PLANNED:
                match next_:
                    case ExportProfileStatus.SCHEDULED:
                        return True
                return False
            case ExportProfileStatus.SCHEDULED:
                match next_:
                    case ExportProfileStatus.IN_PROGRESS | ExportProfileStatus.COMPLETED:
                        return True
                return False
            case ExportProfileStatus.IN_PROGRESS:
                return next_ == ExportProfileStatus.CANCELLED
            case ExportProfileStatus.COMPLETED:
                match next_:
                    case ExportProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'export profile'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling - float(self.version), 2)

    def copy(self) -> ExportProfile:
        return ExportProfile(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            version=self.version,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_profile(code: str, name: str) -> ExportProfile:
    """Starts a export profile in status planned."""
    return ExportProfile(
        code=code,
        name=name,
        ceiling=0.0,
        feature_name="",
        version=0,
        title="",
        status=ExportProfileStatus.PLANNED,
    )


class ExportProfileStore(Protocol):
    """Keeps export profiles by code."""

    def find(self, code: str) -> ExportProfile | None: ...

    def save(self, item: ExportProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportProfile]: ...


@dataclass
class MemoryExportProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportProfile]
    order: list[str]

    def find(self, code: str) -> ExportProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportProfile) -> None:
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

    def list(self) -> list[ExportProfile]:
        out: list[ExportProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_profile_store() -> ExportProfileStore:
    return MemoryExportProfileStore(items={}, order=[])


@dataclass
class CachedExportProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportProfileStore
    entries: dict[str, ExportProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportProfile]:
        return self.inner.list()


def new_cached_export_profile_store(inner: MemoryExportProfileStore, ttl: int, clock: Clock) -> ExportProfileStore:
    return CachedExportProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportProfileQuery:
    """Selects export profiles. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportProfile]) -> list[ExportProfile]:
        matched: list[ExportProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_profiles(store: ExportProfileStore, query: ExportProfileQuery) -> list[ExportProfile]:
    return query.apply(store.list())


class ExportProfileFactor(Protocol):
    """One step of the export profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportProfile, value: float) -> float: ...


@dataclass
class MinimumExportProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExportProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExportProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExportProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExportProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportProfileCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ExportProfile, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ExportProfileEngine:
    """Runs the export profile steps in order and keeps a trace of each."""

    steps: list[ExportProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExportProfile) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ExportProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_export_profile_engine(flags: Registry) -> ExportProfileEngine:
    return ExportProfileEngine(
        steps=[MinimumExportProfileAdjuster(minimum=12.6), PercentExportProfileAdjuster(percent=1.8), RoundingExportProfileAdjuster(step=0.05), FlaggedExportProfileAdjuster(flags=flags, flag="export-profile-manual", percent=5.8), CapExportProfileAdjuster(cap=31662.0), ExportProfileCeilingOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=3.8,
        ceiling=98216.4,
    )


@dataclass
class ExportProfileView:
    """How screens and exports show a export profile."""

    code_text: str
    name: str
    ceiling: str
    feature_name_text: str
    version: str
    title: str
    status_label: str


def to_export_profile_view(item: ExportProfile) -> ExportProfileView:
    return ExportProfileView(
        code_text=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        feature_name_text=item.feature_name,
        version=str(item.version),
        title=truncate(item.title, 40),
        status_label=f"{item.status}".upper(),
    )


def to_export_profile_views(items: list[ExportProfile]) -> list[ExportProfileView]:
    views: list[ExportProfileView] = []
    for item in items:
        views.append(to_export_profile_view(item))
    return views


def sum_export_profile_view(view: ExportProfileView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_version = int(view.version)
    return parsed_ceiling + float(parsed_version)


@dataclass
class ExportProfileReport:
    """Totals of export profiles by name."""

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


def build_export_profile_report(title: str, items: list[ExportProfile], clock: Clock) -> ExportProfileReport:
    groups: dict[str, list[ExportProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ExportProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def export_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def export_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_export_profile_code(code: str) -> str:
    """Puts a export profile code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def probe_export_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
