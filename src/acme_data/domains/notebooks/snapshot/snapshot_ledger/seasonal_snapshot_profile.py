"""Seasonal snapshot profiles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSnapshotProfileStatus(StrEnum):
    """Where a seasonal snapshot profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalSnapshotProfile:
    """A seasonal snapshot profile. Its code is unique within a tenant."""

    code: str
    name: str
    sample_rate: float
    version: int
    attributes: dict[str, str]
    status: SeasonalSnapshotProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotProfileStatus) -> bool:
        match self.status:
            case SeasonalSnapshotProfileStatus.IDLE:
                return next_ == SeasonalSnapshotProfileStatus.DRAINING or next_ == SeasonalSnapshotProfileStatus.STOPPED
            case SeasonalSnapshotProfileStatus.WARMING:
                return next_ == SeasonalSnapshotProfileStatus.READY or next_ == SeasonalSnapshotProfileStatus.DRAINING
            case SeasonalSnapshotProfileStatus.READY:
                match next_:
                    case SeasonalSnapshotProfileStatus.DRAINING | SeasonalSnapshotProfileStatus.STOPPED:
                        return True
                return False
            case SeasonalSnapshotProfileStatus.DRAINING:
                return next_ == SeasonalSnapshotProfileStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalSnapshotProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.version) + self.sample_rate, 2)

    def copy(self) -> SeasonalSnapshotProfile:
        return SeasonalSnapshotProfile(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            version=self.version,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_snapshot_profile(code: str, name: str) -> SeasonalSnapshotProfile:
    """Starts a seasonal snapshot profile in status idle."""
    return SeasonalSnapshotProfile(
        code=code,
        name=name,
        sample_rate=0.0,
        version=0,
        attributes={},
        status=SeasonalSnapshotProfileStatus.IDLE,
    )


class SeasonalSnapshotProfileRule(Protocol):
    """A rule a seasonal snapshot profile must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotProfile) -> list[str]: ...


@dataclass
class SeasonalSnapshotProfileRequiredNameRule:
    message: str

    def check(self, item: SeasonalSnapshotProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalSnapshotProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class SeasonalSnapshotProfileCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSnapshotProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSnapshotProfileValidator:
    """Runs every rule of a seasonal snapshot profile."""

    rules: list[SeasonalSnapshotProfileRule]

    def validate(self, item: SeasonalSnapshotProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSnapshotProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_profile_validator() -> SeasonalSnapshotProfileValidator:
    return SeasonalSnapshotProfileValidator(
        rules=[SeasonalSnapshotProfileRequiredNameRule(message="seasonal snapshot profile needs this field"), SeasonalSnapshotProfileAllowedNameRule(allowed=["batched", "default", "batched"]), SeasonalSnapshotProfileCodePrefixRule(prefix="Q")],
    )


class SeasonalSnapshotProfileStore(Protocol):
    """Keeps seasonal snapshot profiles by code."""

    def find(self, code: str) -> SeasonalSnapshotProfile | None: ...

    def save(self, item: SeasonalSnapshotProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotProfile]: ...


@dataclass
class MemorySeasonalSnapshotProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotProfile]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotProfile) -> None:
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

    def list(self) -> list[SeasonalSnapshotProfile]:
        out: list[SeasonalSnapshotProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_profile_store() -> SeasonalSnapshotProfileStore:
    return MemorySeasonalSnapshotProfileStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotProfileStore
    entries: dict[str, SeasonalSnapshotProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotProfile]:
        return self.inner.list()


def new_cached_seasonal_snapshot_profile_store(
    inner: MemorySeasonalSnapshotProfileStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotProfileStore:
    return CachedSeasonalSnapshotProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotProfileQuery:
    """Selects seasonal snapshot profiles. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotProfile]) -> list[SeasonalSnapshotProfile]:
        matched: list[SeasonalSnapshotProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_profiles(
    store: SeasonalSnapshotProfileStore,
    query: SeasonalSnapshotProfileQuery,
) -> list[SeasonalSnapshotProfile]:
    return query.apply(store.list())


@dataclass
class SeasonalSnapshotProfileView:
    """How screens and exports show a seasonal snapshot profile."""

    code: str
    name: str
    sample_rate: str
    version: str
    status_label: str


def to_seasonal_snapshot_profile_view(item: SeasonalSnapshotProfile) -> SeasonalSnapshotProfileView:
    return SeasonalSnapshotProfileView(
        code=item.code,
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_snapshot_profile_views(items: list[SeasonalSnapshotProfile]) -> list[SeasonalSnapshotProfileView]:
    views: list[SeasonalSnapshotProfileView] = []
    for item in items:
        views.append(to_seasonal_snapshot_profile_view(item))
    return views


def sum_seasonal_snapshot_profile_view(view: SeasonalSnapshotProfileView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_version = int(view.version)
    return parsed_sample_rate + float(parsed_version)


@dataclass
class SeasonalSnapshotProfileReport:
    """Totals of seasonal snapshot profiles by name."""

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


def build_seasonal_snapshot_profile_report(
    title: str,
    items: list[SeasonalSnapshotProfile],
    clock: Clock,
) -> SeasonalSnapshotProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSnapshotProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalSnapshotProfileService:
    """Moves seasonal snapshot profiles through their life cycle and keeps a journal of what it did."""

    store: SeasonalSnapshotProfileStore
    validator: SeasonalSnapshotProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalSnapshotProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal snapshot profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalSnapshotProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_snapshot_profile_service(
    store: SeasonalSnapshotProfileStore,
    clock: Clock,
) -> SeasonalSnapshotProfileService:
    return SeasonalSnapshotProfileService(
        store=store,
        validator=default_seasonal_snapshot_profile_validator(),
        clock=clock,
        journal=[],
    )


def classify_seasonal_snapshot_profile(score: float) -> str:
    """Names the band a seasonal snapshot profile score falls in."""
    if score < 12.8:
        return "critical"
    if score < 68.2:
        return "medium"
    return "high"


def merge_seasonal_snapshot_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_snapshot_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-snapshot-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
