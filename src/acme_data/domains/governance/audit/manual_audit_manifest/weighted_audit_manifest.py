"""Weighted audit manifests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedAuditManifestStatus(StrEnum):
    """Where a weighted audit manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedAuditManifest:
    """A weighted audit manifest as the audit team keeps it."""

    code: str
    title: str
    limit: int
    weight: float
    margin: float
    tags: list[str]
    status: WeightedAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditManifestStatus) -> bool:
        match self.status:
            case WeightedAuditManifestStatus.PROPOSED:
                match next_:
                    case WeightedAuditManifestStatus.APPROVED | WeightedAuditManifestStatus.REJECTED:
                        return True
                return False
            case WeightedAuditManifestStatus.APPROVED:
                match next_:
                    case WeightedAuditManifestStatus.REJECTED | WeightedAuditManifestStatus.WITHDRAWN:
                        return True
                return False
            case WeightedAuditManifestStatus.REJECTED:
                match next_:
                    case WeightedAuditManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.limit) - self.margin, 2)

    def copy(self) -> WeightedAuditManifest:
        return WeightedAuditManifest(
            code=self.code,
            title=self.title,
            limit=self.limit,
            weight=self.weight,
            margin=self.margin,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_audit_manifest(code: str, title: str) -> WeightedAuditManifest:
    """Starts a weighted audit manifest in status proposed."""
    return WeightedAuditManifest(
        code=code,
        title=title,
        limit=0,
        weight=0.0,
        margin=0.0,
        tags=[],
        status=WeightedAuditManifestStatus.PROPOSED,
    )


class WeightedAuditManifestRule(Protocol):
    """A rule a weighted audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditManifest) -> list[str]: ...


@dataclass
class WeightedAuditManifestRequiredCodeRule:
    message: str

    def check(self, item: WeightedAuditManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditManifestMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAuditManifest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditManifestRequiredTitleRule:
    message: str

    def check(self, item: WeightedAuditManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditManifestTitleLengthRule:
    max_length: int

    def check(self, item: WeightedAuditManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditManifestLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAuditManifest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAuditManifest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class WeightedAuditManifestValidator:
    """Runs every rule of a weighted audit manifest."""

    rules: list[WeightedAuditManifestRule]

    def validate(self, item: WeightedAuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_manifest_validator() -> WeightedAuditManifestValidator:
    return WeightedAuditManifestValidator(
        rules=[WeightedAuditManifestRequiredCodeRule(message="weighted audit manifest needs an entry"), WeightedAuditManifestMarginRangeRule(min=7.0, max=3685.6), WeightedAuditManifestRequiredTitleRule(message="weighted audit manifest needs an entry"), WeightedAuditManifestTitleLengthRule(max_length=3600), WeightedAuditManifestLimitRangeRule(min=120, max=120), WeightedAuditManifestWeightRangeRule(min=8.6, max=1219.4)],
    )


class WeightedAuditManifestStore(Protocol):
    """Keeps weighted audit manifests by code."""

    def find(self, code: str) -> WeightedAuditManifest | None: ...

    def save(self, item: WeightedAuditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditManifest]: ...


@dataclass
class MemoryWeightedAuditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditManifest]
    order: list[str]

    def find(self, code: str) -> WeightedAuditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditManifest) -> None:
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

    def list(self) -> list[WeightedAuditManifest]:
        out: list[WeightedAuditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_manifest_store() -> WeightedAuditManifestStore:
    return MemoryWeightedAuditManifestStore(items={}, order=[])


@dataclass
class CachedWeightedAuditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditManifestStore
    entries: dict[str, WeightedAuditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditManifest]:
        return self.inner.list()


def new_cached_weighted_audit_manifest_store(
    inner: MemoryWeightedAuditManifestStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditManifestStore:
    return CachedWeightedAuditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditManifestQuery:
    """Selects weighted audit manifests. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditManifest]) -> list[WeightedAuditManifest]:
        matched: list[WeightedAuditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_manifests(
    store: WeightedAuditManifestStore,
    query: WeightedAuditManifestQuery,
) -> list[WeightedAuditManifest]:
    return query.apply(store.list())


@dataclass
class WeightedAuditManifestView:
    """How screens and exports show a weighted audit manifest."""

    code_text: str
    title: str
    limit: str
    weight_text: str
    margin: str
    status_label: str


def to_weighted_audit_manifest_view(item: WeightedAuditManifest) -> WeightedAuditManifestView:
    return WeightedAuditManifestView(
        code_text=item.code,
        title=item.title,
        limit=str(item.limit),
        weight_text=format(item.weight, ".2f"),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_audit_manifest_views(items: list[WeightedAuditManifest]) -> list[WeightedAuditManifestView]:
    views: list[WeightedAuditManifestView] = []
    for item in items:
        views.append(to_weighted_audit_manifest_view(item))
    return views


def sum_weighted_audit_manifest_view(view: WeightedAuditManifestView) -> float:
    parsed_limit = int(view.limit)
    parsed_weight = float(view.weight_text)
    parsed_margin = float(view.margin)
    return float(parsed_limit) + parsed_weight + parsed_margin


@dataclass
class WeightedAuditManifestReport:
    """Totals of weighted audit manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_weighted_audit_manifest_report(
    title: str,
    items: list[WeightedAuditManifest],
    clock: Clock,
) -> WeightedAuditManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedAuditManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedAuditManifestWorkflow:
    """Moves weighted audit manifests through their life cycle and keeps a journal of what it did."""

    store: WeightedAuditManifestStore
    validator: WeightedAuditManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAuditManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAuditManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_weighted_audit_manifest_workflow(
    store: WeightedAuditManifestStore,
    clock: Clock,
) -> WeightedAuditManifestWorkflow:
    return WeightedAuditManifestWorkflow(
        store=store,
        validator=default_weighted_audit_manifest_validator(),
        clock=clock,
        journal=[],
    )


def weighted_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_audit_manifest(score: float) -> str:
    """Names the band a weighted audit manifest score falls in."""
    if score < 6.4:
        return "medium"
    if score < 32.4:
        return "ok"
    if score < 41.7:
        return "elevated"
    if score < 61.5:
        return "high"
    return "low"


def weighted_audit_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_weighted_audit_manifest_code(code: str) -> str:
    """Puts a weighted audit manifest code in its canonical WAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAM-"):
        return clean
    return f"WAM-{clean.replace(' ', '-')}"
