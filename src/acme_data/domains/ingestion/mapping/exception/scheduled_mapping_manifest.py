"""Scheduled mapping manifests: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.rule.adaptive_sync_run_rule import AdaptiveSyncRunRule
from acme_data.domains.ingestion.sync_run.rule.sync_run_proposal import classify_sync_run_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledMappingManifestStatus(StrEnum):
    """Where a scheduled mapping manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledMappingManifest:
    """One scheduled mapping manifest, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    title: str
    owner_team: str
    maximum: float
    description: str
    locale: str
    revision: int
    status: ScheduledMappingManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingManifestStatus) -> bool:
        match self.status:
            case ScheduledMappingManifestStatus.IDLE:
                return next_ == ScheduledMappingManifestStatus.WARMING or next_ == ScheduledMappingManifestStatus.DRAINING
            case ScheduledMappingManifestStatus.WARMING:
                match next_:
                    case ScheduledMappingManifestStatus.READY | ScheduledMappingManifestStatus.STOPPED:
                        return True
                return False
            case ScheduledMappingManifestStatus.READY:
                return next_ == ScheduledMappingManifestStatus.DRAINING or next_ == ScheduledMappingManifestStatus.STOPPED
            case ScheduledMappingManifestStatus.DRAINING:
                match next_:
                    case ScheduledMappingManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) * self.margin, 2)

    def copy(self) -> ScheduledMappingManifest:
        return ScheduledMappingManifest(
            code=self.code,
            label=self.label,
            margin=self.margin,
            title=self.title,
            owner_team=self.owner_team,
            maximum=self.maximum,
            description=self.description,
            locale=self.locale,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_mapping_manifest(code: str, label: str) -> ScheduledMappingManifest:
    """Starts a scheduled mapping manifest in status idle."""
    return ScheduledMappingManifest(
        code=code,
        label=label,
        margin=0.0,
        title="",
        owner_team="",
        maximum=0.0,
        description="",
        locale="",
        revision=0,
        status=ScheduledMappingManifestStatus.IDLE,
    )


class ScheduledMappingManifestRule(Protocol):
    """A rule a scheduled mapping manifest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingManifest) -> list[str]: ...


@dataclass
class ScheduledMappingManifestTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingManifestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledMappingManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ScheduledMappingManifestRequiredOwnerTeamRule:
    message: str

    def check(self, item: ScheduledMappingManifest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingManifestValidator:
    """Runs every rule of a scheduled mapping manifest."""

    rules: list[ScheduledMappingManifestRule]

    def validate(self, item: ScheduledMappingManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledMappingManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_manifest_validator() -> ScheduledMappingManifestValidator:
    return ScheduledMappingManifestValidator(
        rules=[ScheduledMappingManifestTitleLengthRule(max_length=3600), ScheduledMappingManifestAllowedTitleRule(allowed=[]), ScheduledMappingManifestRequiredOwnerTeamRule(message="scheduled mapping manifest needs a value")],
    )


class ScheduledMappingManifestStore(Protocol):
    """Keeps scheduled mapping manifests by code."""

    def find(self, code: str) -> ScheduledMappingManifest | None: ...

    def save(self, item: ScheduledMappingManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMappingManifest]: ...


@dataclass
class MemoryScheduledMappingManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMappingManifest]
    order: list[str]

    def find(self, code: str) -> ScheduledMappingManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMappingManifest) -> None:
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

    def list(self) -> list[ScheduledMappingManifest]:
        out: list[ScheduledMappingManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_mapping_manifest_store() -> ScheduledMappingManifestStore:
    return MemoryScheduledMappingManifestStore(items={}, order=[])


@dataclass
class CachedScheduledMappingManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMappingManifestStore
    entries: dict[str, ScheduledMappingManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMappingManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMappingManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMappingManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMappingManifest]:
        return self.inner.list()


def new_cached_scheduled_mapping_manifest_store(
    inner: MemoryScheduledMappingManifestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMappingManifestStore:
    return CachedScheduledMappingManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMappingManifestQuery:
    """Selects scheduled mapping manifests. Empty fields match all."""

    owner_team: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMappingManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMappingManifest]) -> list[ScheduledMappingManifest]:
        matched: list[ScheduledMappingManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_mapping_manifests(
    store: ScheduledMappingManifestStore,
    query: ScheduledMappingManifestQuery,
) -> list[ScheduledMappingManifest]:
    return query.apply(store.list())


@dataclass
class ScheduledMappingManifestView:
    """How screens and exports show a scheduled mapping manifest."""

    code: str
    label_text: str
    margin: str
    title: str
    owner_team: str
    maximum: str
    description: str
    locale: str
    revision_text: str
    status_label: str


def to_scheduled_mapping_manifest_view(item: ScheduledMappingManifest) -> ScheduledMappingManifestView:
    return ScheduledMappingManifestView(
        code=item.code,
        label_text=item.label,
        margin=format(item.margin, ".2f"),
        title=item.title,
        owner_team=item.owner_team,
        maximum=format(item.maximum, ".2f"),
        description=truncate(item.description, 40),
        locale=truncate(item.locale, 120),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_mapping_manifest_views(
    items: list[ScheduledMappingManifest],
) -> list[ScheduledMappingManifestView]:
    views: list[ScheduledMappingManifestView] = []
    for item in items:
        views.append(to_scheduled_mapping_manifest_view(item))
    return views


def sum_scheduled_mapping_manifest_view(view: ScheduledMappingManifestView) -> float:
    parsed_margin = float(view.margin)
    parsed_maximum = float(view.maximum)
    parsed_revision = int(view.revision_text)
    return parsed_margin + parsed_maximum + float(parsed_revision)


@dataclass
class ScheduledMappingManifestReport:
    """Totals of scheduled mapping manifests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_scheduled_mapping_manifest_report(
    title: str,
    items: list[ScheduledMappingManifest],
    clock: Clock,
) -> ScheduledMappingManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMappingManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_mapping_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_scheduled_mapping_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-mapping-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_mapping_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_mapping_manifest_code(code: str) -> str:
    """Puts a scheduled mapping manifest code in its canonical SMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMM-"):
        return clean
    return f"SMM-{clean.replace(' ', '-')}"


def summarize_adaptive_sync_run_rules_for_manifest(items: list[AdaptiveSyncRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_mapping_manifests_from_rule(
    items: list[AdaptiveSyncRunRule],
) -> list[ScheduledMappingManifest]:
    out: list[ScheduledMappingManifest] = []
    for item in items:
        derived = new_scheduled_mapping_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_scheduled_mapping_manifest(item: ScheduledMappingManifest) -> str:
    return classify_sync_run_proposal(item.adjusted_exposure())
