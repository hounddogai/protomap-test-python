"""Rolling variant manifests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingVariantManifestStatus(StrEnum):
    """Where a rolling variant manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingVariantManifest:
    """A rolling variant manifest. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    owner_team: str
    version: int
    pinned: bool
    status: RollingVariantManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingVariantManifestStatus) -> bool:
        match self.status:
            case RollingVariantManifestStatus.OPEN:
                return next_ == RollingVariantManifestStatus.IN_REVIEW or next_ == RollingVariantManifestStatus.REOPENED
            case RollingVariantManifestStatus.IN_REVIEW:
                match next_:
                    case RollingVariantManifestStatus.ARCHIVED:
                        return True
                return False
            case RollingVariantManifestStatus.RESOLVED:
                match next_:
                    case RollingVariantManifestStatus.REOPENED | RollingVariantManifestStatus.ARCHIVED:
                        return True
                return False
            case RollingVariantManifestStatus.REOPENED:
                match next_:
                    case RollingVariantManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingVariantManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'rolling variant manifest'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.version) * self.ceiling, 2)

    def copy(self) -> RollingVariantManifest:
        return RollingVariantManifest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            version=self.version,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_variant_manifest(code: str, name: str) -> RollingVariantManifest:
    """Starts a rolling variant manifest in status open."""
    return RollingVariantManifest(
        code=code,
        name=name,
        ceiling=0.0,
        owner_team="",
        version=0,
        pinned=False,
        status=RollingVariantManifestStatus.OPEN,
    )


class RollingVariantManifestRule(Protocol):
    """A rule a rolling variant manifest must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantManifest) -> list[str]: ...


@dataclass
class RollingVariantManifestCodePrefixRule:
    prefix: str

    def check(self, item: RollingVariantManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingVariantManifestAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: RollingVariantManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class RollingVariantManifestCodeLengthRule:
    max_length: int

    def check(self, item: RollingVariantManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantManifestNameLengthRule:
    max_length: int

    def check(self, item: RollingVariantManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantManifestPinnedGuardRule:
    limit: float

    def check(self, item: RollingVariantManifest) -> list[str]:
        if item.pinned and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingVariantManifestValidator:
    """Runs every rule of a rolling variant manifest."""

    rules: list[RollingVariantManifestRule]

    def validate(self, item: RollingVariantManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingVariantManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_manifest_validator() -> RollingVariantManifestValidator:
    return RollingVariantManifestValidator(
        rules=[RollingVariantManifestCodePrefixRule(prefix="OPS"), RollingVariantManifestAllowedOwnerTeamRule(allowed=["batched", "batched", "seasonal"]), RollingVariantManifestCodeLengthRule(max_length=16), RollingVariantManifestNameLengthRule(max_length=64), RollingVariantManifestPinnedGuardRule(limit=1.4)],
    )


class RollingVariantManifestStore(Protocol):
    """Keeps rolling variant manifests by code."""

    def find(self, code: str) -> RollingVariantManifest | None: ...

    def save(self, item: RollingVariantManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingVariantManifest]: ...


@dataclass
class MemoryRollingVariantManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingVariantManifest]
    order: list[str]

    def find(self, code: str) -> RollingVariantManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingVariantManifest) -> None:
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

    def list(self) -> list[RollingVariantManifest]:
        out: list[RollingVariantManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_variant_manifest_store() -> RollingVariantManifestStore:
    return MemoryRollingVariantManifestStore(items={}, order=[])


@dataclass
class CachedRollingVariantManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingVariantManifestStore
    entries: dict[str, RollingVariantManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingVariantManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingVariantManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingVariantManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingVariantManifest]:
        return self.inner.list()


def new_cached_rolling_variant_manifest_store(
    inner: MemoryRollingVariantManifestStore,
    ttl: int,
    clock: Clock,
) -> RollingVariantManifestStore:
    return CachedRollingVariantManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingVariantManifestQuery:
    """Selects rolling variant manifests. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingVariantManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingVariantManifest]) -> list[RollingVariantManifest]:
        matched: list[RollingVariantManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_variant_manifests(
    store: RollingVariantManifestStore,
    query: RollingVariantManifestQuery,
) -> list[RollingVariantManifest]:
    return query.apply(store.list())


@dataclass
class RollingVariantManifestView:
    """How screens and exports show a rolling variant manifest."""

    code_text: str
    name: str
    ceiling_text: str
    owner_team: str
    version_text: str
    pinned: str
    status_label: str


def to_rolling_variant_manifest_view(item: RollingVariantManifest) -> RollingVariantManifestView:
    return RollingVariantManifestView(
        code_text=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        owner_team=item.owner_team,
        version_text=str(item.version),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_variant_manifest_views(items: list[RollingVariantManifest]) -> list[RollingVariantManifestView]:
    views: list[RollingVariantManifestView] = []
    for item in items:
        views.append(to_rolling_variant_manifest_view(item))
    return views


def sum_rolling_variant_manifest_view(view: RollingVariantManifestView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_version = int(view.version_text)
    return parsed_ceiling + float(parsed_version)


@dataclass
class RollingVariantManifestReport:
    """Totals of rolling variant manifests by owner team."""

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


def build_rolling_variant_manifest_report(
    title: str,
    items: list[RollingVariantManifest],
    clock: Clock,
) -> RollingVariantManifestReport:
    groups: dict[str, list[RollingVariantManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingVariantManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RollingVariantManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingVariantManifestWorkflow:
    """Moves rolling variant manifests through their life cycle and keeps a journal of what it did."""

    store: RollingVariantManifestStore
    validator: RollingVariantManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingVariantManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling variant manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingVariantManifestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_rolling_variant_manifest_workflow(
    store: RollingVariantManifestStore,
    clock: Clock,
) -> RollingVariantManifestWorkflow:
    return RollingVariantManifestWorkflow(
        store=store,
        validator=default_rolling_variant_manifest_validator(),
        clock=clock,
        journal=[],
    )


def rolling_variant_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def rolling_variant_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_rolling_variant_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
