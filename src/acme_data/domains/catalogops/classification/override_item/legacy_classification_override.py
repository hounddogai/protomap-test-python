"""Legacy classification overrides: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyClassificationOverrideStatus(StrEnum):
    """Where a legacy classification override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyClassificationOverride:
    """A legacy classification override as the classification team keeps it."""

    code: str
    label: str
    region: str
    watermark: int
    dataset_id: str
    grace_days: int
    quantity: int
    feature_name: str
    amount: float
    revision: int
    model_id: str
    status: LegacyClassificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyClassificationOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyClassificationOverrideStatus) -> bool:
        match self.status:
            case LegacyClassificationOverrideStatus.PLANNED:
                match next_:
                    case LegacyClassificationOverrideStatus.IN_PROGRESS | LegacyClassificationOverrideStatus.CANCELLED:
                        return True
                return False
            case LegacyClassificationOverrideStatus.SCHEDULED:
                return next_ == LegacyClassificationOverrideStatus.IN_PROGRESS or next_ == LegacyClassificationOverrideStatus.CANCELLED
            case LegacyClassificationOverrideStatus.IN_PROGRESS:
                return next_ == LegacyClassificationOverrideStatus.COMPLETED
            case LegacyClassificationOverrideStatus.COMPLETED:
                return next_ == LegacyClassificationOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyClassificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy classification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) - float(self.grace_days), 2)

    def copy(self) -> LegacyClassificationOverride:
        return LegacyClassificationOverride(
            code=self.code,
            label=self.label,
            region=self.region,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            quantity=self.quantity,
            feature_name=self.feature_name,
            amount=self.amount,
            revision=self.revision,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_classification_override(code: str, label: str) -> LegacyClassificationOverride:
    """Starts a legacy classification override in status planned."""
    return LegacyClassificationOverride(
        code=code,
        label=label,
        region="",
        watermark=0,
        dataset_id="",
        grace_days=0,
        quantity=0,
        feature_name="",
        amount=0.0,
        revision=0,
        model_id="",
        status=LegacyClassificationOverrideStatus.PLANNED,
    )


class LegacyClassificationOverrideRule(Protocol):
    """A rule a legacy classification override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyClassificationOverride) -> list[str]: ...


@dataclass
class LegacyClassificationOverrideDatasetIdLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationOverride) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationOverrideCodeLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationOverrideRequiredCodeRule:
    message: str

    def check(self, item: LegacyClassificationOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyClassificationOverrideValidator:
    """Runs every rule of a legacy classification override."""

    rules: list[LegacyClassificationOverrideRule]

    def validate(self, item: LegacyClassificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyClassificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyClassificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_classification_override_validator() -> LegacyClassificationOverrideValidator:
    return LegacyClassificationOverrideValidator(
        rules=[LegacyClassificationOverrideDatasetIdLengthRule(max_length=80), LegacyClassificationOverrideCodeLengthRule(max_length=64), LegacyClassificationOverrideRequiredCodeRule(message="legacy classification override needs an entry")],
    )


class LegacyClassificationOverrideStore(Protocol):
    """Keeps legacy classification overrides by code."""

    def find(self, code: str) -> LegacyClassificationOverride | None: ...

    def save(self, item: LegacyClassificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyClassificationOverride]: ...


@dataclass
class MemoryLegacyClassificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyClassificationOverride]
    order: list[str]

    def find(self, code: str) -> LegacyClassificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyClassificationOverride) -> None:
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

    def list(self) -> list[LegacyClassificationOverride]:
        out: list[LegacyClassificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_classification_override_store() -> LegacyClassificationOverrideStore:
    return MemoryLegacyClassificationOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyClassificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyClassificationOverrideStore
    entries: dict[str, LegacyClassificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyClassificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyClassificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyClassificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyClassificationOverride]:
        return self.inner.list()


def new_cached_legacy_classification_override_store(
    inner: MemoryLegacyClassificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyClassificationOverrideStore:
    return CachedLegacyClassificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyClassificationOverrideQuery:
    """Selects legacy classification overrides. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyClassificationOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyClassificationOverride]) -> list[LegacyClassificationOverride]:
        matched: list[LegacyClassificationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_classification_overrides(
    store: LegacyClassificationOverrideStore,
    query: LegacyClassificationOverrideQuery,
) -> list[LegacyClassificationOverride]:
    return query.apply(store.list())


@dataclass
class LegacyClassificationOverrideView:
    """How screens and exports show a legacy classification override."""

    code: str
    label: str
    region_text: str
    watermark: str
    dataset_id: str
    grace_days: str
    quantity_text: str
    feature_name_text: str
    amount_text: str
    revision: str
    model_id: str
    status_label: str


def to_legacy_classification_override_view(item: LegacyClassificationOverride) -> LegacyClassificationOverrideView:
    return LegacyClassificationOverrideView(
        code=item.code,
        label=item.label,
        region_text=item.region,
        watermark=str(item.watermark),
        dataset_id=item.dataset_id,
        grace_days=str(item.grace_days),
        quantity_text=str(item.quantity),
        feature_name_text=truncate(item.feature_name, 80),
        amount_text=format(item.amount, ".2f"),
        revision=str(item.revision),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_classification_override_views(
    items: list[LegacyClassificationOverride],
) -> list[LegacyClassificationOverrideView]:
    views: list[LegacyClassificationOverrideView] = []
    for item in items:
        views.append(to_legacy_classification_override_view(item))
    return views


def sum_legacy_classification_override_view(view: LegacyClassificationOverrideView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_grace_days = int(view.grace_days)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_watermark) + float(parsed_grace_days) + float(parsed_quantity)


def legacy_classification_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_classification_override(score: float) -> str:
    """Names the band a legacy classification override score falls in."""
    if score < 9.9:
        return "elevated"
    if score < 51.0:
        return "high"
    return "ok"
