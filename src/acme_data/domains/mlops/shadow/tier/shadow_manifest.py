"""Shadow manifests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowManifestStatus(StrEnum):
    """Where a shadow manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowManifest:
    """The record of a shadow manifest and its current status."""

    code: str
    name: str
    feature_name: str
    summary: str
    watermark: int
    duration_minutes: int
    status: ShadowManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowManifestStatus) -> bool:
        match self.status:
            case ShadowManifestStatus.IDLE:
                match next_:
                    case ShadowManifestStatus.DRAINING:
                        return True
                return False
            case ShadowManifestStatus.WARMING:
                return next_ == ShadowManifestStatus.READY or next_ == ShadowManifestStatus.DRAINING
            case ShadowManifestStatus.READY:
                return next_ == ShadowManifestStatus.DRAINING
            case ShadowManifestStatus.DRAINING:
                match next_:
                    case ShadowManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) * float(self.duration_minutes), 2)

    def copy(self) -> ShadowManifest:
        return ShadowManifest(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            summary=self.summary,
            watermark=self.watermark,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_shadow_manifest(code: str, name: str) -> ShadowManifest:
    """Starts a shadow manifest in status idle."""
    return ShadowManifest(
        code=code,
        name=name,
        feature_name="",
        summary="",
        watermark=0,
        duration_minutes=0,
        status=ShadowManifestStatus.IDLE,
    )


class ShadowManifestRule(Protocol):
    """A rule a shadow manifest must pass. Check returns its problems, or none."""

    def check(self, item: ShadowManifest) -> list[str]: ...


@dataclass
class ShadowManifestRequiredNameRule:
    message: str

    def check(self, item: ShadowManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowManifestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ShadowManifest) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowManifestNameLengthRule:
    max_length: int

    def check(self, item: ShadowManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowManifestRequiredFeatureNameRule:
    message: str

    def check(self, item: ShadowManifest) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowManifestCodeLengthRule:
    max_length: int

    def check(self, item: ShadowManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowManifestSummaryLengthRule:
    max_length: int

    def check(self, item: ShadowManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowManifestValidator:
    """Runs every rule of a shadow manifest."""

    rules: list[ShadowManifestRule]

    def validate(self, item: ShadowManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_manifest_validator() -> ShadowManifestValidator:
    return ShadowManifestValidator(
        rules=[ShadowManifestRequiredNameRule(message="shadow manifest needs an entry"), ShadowManifestDurationMinutesRangeRule(min=80, max=3600), ShadowManifestNameLengthRule(max_length=16), ShadowManifestRequiredFeatureNameRule(message="shadow manifest needs this field"), ShadowManifestCodeLengthRule(max_length=255), ShadowManifestSummaryLengthRule(max_length=3600)],
    )


class ShadowManifestStore(Protocol):
    """Keeps shadow manifests by code."""

    def find(self, code: str) -> ShadowManifest | None: ...

    def save(self, item: ShadowManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowManifest]: ...


@dataclass
class MemoryShadowManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowManifest]
    order: list[str]

    def find(self, code: str) -> ShadowManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowManifest) -> None:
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

    def list(self) -> list[ShadowManifest]:
        out: list[ShadowManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_manifest_store() -> ShadowManifestStore:
    return MemoryShadowManifestStore(items={}, order=[])


@dataclass
class CachedShadowManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowManifestStore
    entries: dict[str, ShadowManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowManifest]:
        return self.inner.list()


def new_cached_shadow_manifest_store(
    inner: MemoryShadowManifestStore,
    ttl: int,
    clock: Clock,
) -> ShadowManifestStore:
    return CachedShadowManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowManifestQuery:
    """Selects shadow manifests. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowManifest]) -> list[ShadowManifest]:
        matched: list[ShadowManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_manifests(store: ShadowManifestStore, query: ShadowManifestQuery) -> list[ShadowManifest]:
    return query.apply(store.list())


@dataclass
class ShadowManifestReport:
    """Totals of shadow manifests by name."""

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


def build_shadow_manifest_report(title: str, items: list[ShadowManifest], clock: Clock) -> ShadowManifestReport:
    groups: dict[str, list[ShadowManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ShadowManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowManifestCoordinator:
    """Moves shadow manifests through their life cycle and keeps a journal of what it did."""

    store: ShadowManifestStore
    validator: ShadowManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_shadow_manifest_coordinator(store: ShadowManifestStore, clock: Clock) -> ShadowManifestCoordinator:
    return ShadowManifestCoordinator(
        store=store,
        validator=default_shadow_manifest_validator(),
        clock=clock,
        journal=[],
    )


def shadow_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_shadow_manifest(score: float) -> str:
    """Names the band a shadow manifest score falls in."""
    if score < 33.1:
        return "minimal"
    if score < 75.6:
        return "critical"
    if score < 87.5:
        return "ok"
    if score < 90.3:
        return "high"
    return "medium"


def shadow_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28556.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28556.0:
            break
        spent += amount
        accepted += 1
    return accepted
