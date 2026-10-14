"""Legacy feature view mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.allocation.default_shadow_adjustment import default_shadow_adjustment_weight
from acme_data.domains.mlops.shadow.allocation.lenient_shadow_allocation import LenientShadowAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyFeatureViewMappingStatus(StrEnum):
    """Where a legacy feature view mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyFeatureViewMapping:
    """The record of a legacy feature view mapping and its current status."""

    code: str
    label: str
    reviewer: str
    revision: int
    sequence: int
    freshness_hours: int
    visible: bool
    budget: float
    tags: list[str]
    ratio: float
    status: LegacyFeatureViewMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewMappingStatus) -> bool:
        match self.status:
            case LegacyFeatureViewMappingStatus.REQUESTED:
                return next_ == LegacyFeatureViewMappingStatus.GRANTED or next_ == LegacyFeatureViewMappingStatus.REVOKED
            case LegacyFeatureViewMappingStatus.GRANTED:
                return next_ == LegacyFeatureViewMappingStatus.REVOKED or next_ == LegacyFeatureViewMappingStatus.EXPIRED
            case LegacyFeatureViewMappingStatus.REVOKED:
                match next_:
                    case LegacyFeatureViewMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyFeatureViewMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.sequence) - self.budget, 2)

    def copy(self) -> LegacyFeatureViewMapping:
        return LegacyFeatureViewMapping(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            revision=self.revision,
            sequence=self.sequence,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            budget=self.budget,
            tags=self.tags,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_feature_view_mapping(code: str, label: str) -> LegacyFeatureViewMapping:
    """Starts a legacy feature view mapping in status requested."""
    return LegacyFeatureViewMapping(
        code=code,
        label=label,
        reviewer="",
        revision=0,
        sequence=0,
        freshness_hours=0,
        visible=False,
        budget=0.0,
        tags=[],
        ratio=0.0,
        status=LegacyFeatureViewMappingStatus.REQUESTED,
    )


class LegacyFeatureViewMappingRule(Protocol):
    """A rule a legacy feature view mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewMapping) -> list[str]: ...


@dataclass
class LegacyFeatureViewMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewMapping) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyFeatureViewMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyFeatureViewMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class LegacyFeatureViewMappingRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewMapping) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyFeatureViewMappingReviewerLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewMapping) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewMappingValidator:
    """Runs every rule of a legacy feature view mapping."""

    rules: list[LegacyFeatureViewMappingRule]

    def validate(self, item: LegacyFeatureViewMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyFeatureViewMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_mapping_validator() -> LegacyFeatureViewMappingValidator:
    return LegacyFeatureViewMappingValidator(
        rules=[LegacyFeatureViewMappingSequenceRangeRule(min=32, max=120), LegacyFeatureViewMappingAllowedLabelRule(allowed=["manual", "regional"]), LegacyFeatureViewMappingRevisionRangeRule(min=120, max=255), LegacyFeatureViewMappingReviewerLengthRule(max_length=32)],
    )


class LegacyFeatureViewMappingStore(Protocol):
    """Keeps legacy feature view mappings by code."""

    def find(self, code: str) -> LegacyFeatureViewMapping | None: ...

    def save(self, item: LegacyFeatureViewMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewMapping]: ...


@dataclass
class MemoryLegacyFeatureViewMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewMapping]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewMapping) -> None:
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

    def list(self) -> list[LegacyFeatureViewMapping]:
        out: list[LegacyFeatureViewMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_mapping_store() -> LegacyFeatureViewMappingStore:
    return MemoryLegacyFeatureViewMappingStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewMappingStore
    entries: dict[str, LegacyFeatureViewMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewMapping]:
        return self.inner.list()


def new_cached_legacy_feature_view_mapping_store(
    inner: MemoryLegacyFeatureViewMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewMappingStore:
    return CachedLegacyFeatureViewMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewMappingQuery:
    """Selects legacy feature view mappings. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewMapping]) -> list[LegacyFeatureViewMapping]:
        matched: list[LegacyFeatureViewMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_mappings(
    store: LegacyFeatureViewMappingStore,
    query: LegacyFeatureViewMappingQuery,
) -> list[LegacyFeatureViewMapping]:
    return query.apply(store.list())


@dataclass
class LegacyFeatureViewMappingView:
    """How screens and exports show a legacy feature view mapping."""

    code: str
    label_text: str
    reviewer: str
    revision: str
    sequence: str
    freshness_hours: str
    visible: str
    budget: str
    ratio: str
    status_label: str


def to_legacy_feature_view_mapping_view(item: LegacyFeatureViewMapping) -> LegacyFeatureViewMappingView:
    return LegacyFeatureViewMappingView(
        code=item.code,
        label_text=truncate(item.label, 80),
        reviewer=item.reviewer,
        revision=str(item.revision),
        sequence=str(item.sequence),
        freshness_hours=str(item.freshness_hours),
        visible=f"{item.visible}",
        budget=format(item.budget, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_feature_view_mapping_views(
    items: list[LegacyFeatureViewMapping],
) -> list[LegacyFeatureViewMappingView]:
    views: list[LegacyFeatureViewMappingView] = []
    for item in items:
        views.append(to_legacy_feature_view_mapping_view(item))
    return views


def sum_legacy_feature_view_mapping_view(view: LegacyFeatureViewMappingView) -> float:
    parsed_revision = int(view.revision)
    parsed_sequence = int(view.sequence)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_revision) + float(parsed_sequence) + float(parsed_freshness_hours)


@dataclass
class LegacyFeatureViewMappingReport:
    """Totals of legacy feature view mappings by label."""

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


def build_legacy_feature_view_mapping_report(
    title: str,
    items: list[LegacyFeatureViewMapping],
    clock: Clock,
) -> LegacyFeatureViewMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyFeatureViewMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyFeatureViewMappingService:
    """Moves legacy feature view mappings through their life cycle and keeps a journal of what it did."""

    store: LegacyFeatureViewMappingStore
    validator: LegacyFeatureViewMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyFeatureViewMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyFeatureViewMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_legacy_feature_view_mapping_service(
    store: LegacyFeatureViewMappingStore,
    clock: Clock,
) -> LegacyFeatureViewMappingService:
    return LegacyFeatureViewMappingService(
        store=store,
        validator=default_legacy_feature_view_mapping_validator(),
        clock=clock,
        journal=[],
    )


def legacy_feature_view_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_feature_view_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90027.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90027.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_feature_view_mapping_code(code: str) -> str:
    """Puts a legacy feature view mapping code in its canonical LFVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LFVM-"):
        return clean
    return f"LFVM-{clean.replace(' ', '-')}"


def legacy_feature_view_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_lenient_shadow_allocations_for_mapping(items: list[LenientShadowAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_feature_view_mappings_from_allocation(
    items: list[LenientShadowAllocation],
) -> list[LegacyFeatureViewMapping]:
    out: list[LegacyFeatureViewMapping] = []
    for item in items:
        derived = new_legacy_feature_view_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_legacy_feature_view_mapping(item: LegacyFeatureViewMapping) -> float:
    return default_shadow_adjustment_weight(8, True)
