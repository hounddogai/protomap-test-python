"""Regional cell run digests: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.manifests.fallback_export_cycle import classify_fallback_export_cycle
from acme_data.domains.notebooks.export_item.manifests.legacy_export_manifest import LegacyExportManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalCellRunDigestStatus(StrEnum):
    """Where a regional cell run digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalCellRunDigest:
    """A regional cell run digest. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    owner_team: str
    window_days: int
    status: RegionalCellRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCellRunDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalCellRunDigestStatus) -> bool:
        match self.status:
            case RegionalCellRunDigestStatus.NEW:
                match next_:
                    case RegionalCellRunDigestStatus.QUEUED:
                        return True
                return False
            case RegionalCellRunDigestStatus.QUEUED:
                match next_:
                    case RegionalCellRunDigestStatus.DONE | RegionalCellRunDigestStatus.FAILED:
                        return True
                return False
            case RegionalCellRunDigestStatus.RUNNING:
                match next_:
                    case RegionalCellRunDigestStatus.DONE | RegionalCellRunDigestStatus.FAILED:
                        return True
                return False
            case RegionalCellRunDigestStatus.DONE:
                return next_ == RegionalCellRunDigestStatus.FAILED
        return False

    def move_to(self, next_: RegionalCellRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cell run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.window_days) * self.rate, 2)

    def copy(self) -> RegionalCellRunDigest:
        return RegionalCellRunDigest(
            code=self.code,
            label=self.label,
            rate=self.rate,
            owner_team=self.owner_team,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_cell_run_digest(code: str, label: str) -> RegionalCellRunDigest:
    """Starts a regional cell run digest in status new."""
    return RegionalCellRunDigest(
        code=code,
        label=label,
        rate=0.0,
        owner_team="",
        window_days=0,
        status=RegionalCellRunDigestStatus.NEW,
    )


class RegionalCellRunDigestRule(Protocol):
    """A rule a regional cell run digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCellRunDigest) -> list[str]: ...


@dataclass
class RegionalCellRunDigestAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is out of range"]
        return []


@dataclass
class RegionalCellRunDigestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCellRunDigestRequiredLabelRule:
    message: str

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunDigestLabelLengthRule:
    max_length: int

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCellRunDigestRequiredOwnerTeamRule:
    message: str

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCellRunDigest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCellRunDigestValidator:
    """Runs every rule of a regional cell run digest."""

    rules: list[RegionalCellRunDigestRule]

    def validate(self, item: RegionalCellRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCellRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCellRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cell_run_digest_validator() -> RegionalCellRunDigestValidator:
    return RegionalCellRunDigestValidator(
        rules=[RegionalCellRunDigestAllowedOwnerTeamRule(allowed=["seasonal", "primary", "lenient"]), RegionalCellRunDigestOwnerTeamLengthRule(max_length=64), RegionalCellRunDigestRequiredLabelRule(message="regional cell run digest needs this field"), RegionalCellRunDigestLabelLengthRule(max_length=3600), RegionalCellRunDigestRequiredOwnerTeamRule(message="regional cell run digest needs a value"), RegionalCellRunDigestRateRangeRule(min=0.9, max=3509.9)],
    )


class RegionalCellRunDigestStore(Protocol):
    """Keeps regional cell run digests by code."""

    def find(self, code: str) -> RegionalCellRunDigest | None: ...

    def save(self, item: RegionalCellRunDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCellRunDigest]: ...


@dataclass
class MemoryRegionalCellRunDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCellRunDigest]
    order: list[str]

    def find(self, code: str) -> RegionalCellRunDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCellRunDigest) -> None:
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

    def list(self) -> list[RegionalCellRunDigest]:
        out: list[RegionalCellRunDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cell_run_digest_store() -> RegionalCellRunDigestStore:
    return MemoryRegionalCellRunDigestStore(items={}, order=[])


@dataclass
class CachedRegionalCellRunDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCellRunDigestStore
    entries: dict[str, RegionalCellRunDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCellRunDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCellRunDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCellRunDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCellRunDigest]:
        return self.inner.list()


def new_cached_regional_cell_run_digest_store(
    inner: MemoryRegionalCellRunDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalCellRunDigestStore:
    return CachedRegionalCellRunDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCellRunDigestQuery:
    """Selects regional cell run digests. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCellRunDigest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCellRunDigest]) -> list[RegionalCellRunDigest]:
        matched: list[RegionalCellRunDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cell_run_digests(
    store: RegionalCellRunDigestStore,
    query: RegionalCellRunDigestQuery,
) -> list[RegionalCellRunDigest]:
    return query.apply(store.list())


@dataclass
class RegionalCellRunDigestView:
    """How screens and exports show a regional cell run digest."""

    code: str
    label_text: str
    rate: str
    owner_team: str
    window_days_text: str
    status_label: str


def to_regional_cell_run_digest_view(item: RegionalCellRunDigest) -> RegionalCellRunDigestView:
    return RegionalCellRunDigestView(
        code=item.code,
        label_text=truncate(item.label, 64),
        rate=format(item.rate, ".2f"),
        owner_team=item.owner_team,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cell_run_digest_views(items: list[RegionalCellRunDigest]) -> list[RegionalCellRunDigestView]:
    views: list[RegionalCellRunDigestView] = []
    for item in items:
        views.append(to_regional_cell_run_digest_view(item))
    return views


def sum_regional_cell_run_digest_view(view: RegionalCellRunDigestView) -> float:
    parsed_rate = float(view.rate)
    parsed_window_days = int(view.window_days_text)
    return parsed_rate + float(parsed_window_days)


def merge_regional_cell_run_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_cell_run_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_cell_run_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_regional_cell_run_digest_code(code: str) -> str:
    """Puts a regional cell run digest code in its canonical RCRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRD-"):
        return clean
    return f"RCRD-{clean.replace(' ', '-')}"


def summarize_legacy_export_manifests_for_digest(items: list[LegacyExportManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_cell_run_digests_from_manifest(
    items: list[LegacyExportManifest],
) -> list[RegionalCellRunDigest]:
    out: list[RegionalCellRunDigest] = []
    for item in items:
        derived = new_regional_cell_run_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_regional_cell_run_digest(item: RegionalCellRunDigest) -> str:
    return classify_fallback_export_cycle(item.projected_total())
