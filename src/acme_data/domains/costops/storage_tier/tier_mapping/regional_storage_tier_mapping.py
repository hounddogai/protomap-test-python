"""Regional storage tier mappings: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.mapping.storage_tier_schedule import storage_tier_schedule_weight
from acme_data.domains.costops.storage_tier.mapping.tiered_storage_tier_mapping import TieredStorageTierMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RegionalStorageTierMappingStatus(StrEnum):
    """Where a regional storage tier mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalStorageTierMapping:
    """A regional storage tier mapping as the storage tier team keeps it."""

    code: str
    label: str
    window_days: int
    grace_days: int
    discount: float
    job_id: str
    status: RegionalStorageTierMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStorageTierMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalStorageTierMappingStatus) -> bool:
        match self.status:
            case RegionalStorageTierMappingStatus.PROPOSED:
                match next_:
                    case RegionalStorageTierMappingStatus.APPROVED | RegionalStorageTierMappingStatus.REJECTED:
                        return True
                return False
            case RegionalStorageTierMappingStatus.APPROVED:
                match next_:
                    case RegionalStorageTierMappingStatus.REJECTED | RegionalStorageTierMappingStatus.WITHDRAWN:
                        return True
                return False
            case RegionalStorageTierMappingStatus.REJECTED:
                return next_ == RegionalStorageTierMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalStorageTierMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional storage tier mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) + float(self.grace_days), 2)

    def copy(self) -> RegionalStorageTierMapping:
        return RegionalStorageTierMapping(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            grace_days=self.grace_days,
            discount=self.discount,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_storage_tier_mapping(code: str, label: str) -> RegionalStorageTierMapping:
    """Starts a regional storage tier mapping in status proposed."""
    return RegionalStorageTierMapping(
        code=code,
        label=label,
        window_days=0,
        grace_days=0,
        discount=0.0,
        job_id="",
        status=RegionalStorageTierMappingStatus.PROPOSED,
    )


class RegionalStorageTierMappingRule(Protocol):
    """A rule a regional storage tier mapping must pass. Check returns its problems, or none."""

    def check(self, item: RegionalStorageTierMapping) -> list[str]: ...


@dataclass
class RegionalStorageTierMappingDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalStorageTierMapping) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RegionalStorageTierMappingJobIdLengthRule:
    max_length: int

    def check(self, item: RegionalStorageTierMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStorageTierMappingLabelLengthRule:
    max_length: int

    def check(self, item: RegionalStorageTierMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStorageTierMappingRequiredCodeRule:
    message: str

    def check(self, item: RegionalStorageTierMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalStorageTierMappingGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalStorageTierMapping) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalStorageTierMappingValidator:
    """Runs every rule of a regional storage tier mapping."""

    rules: list[RegionalStorageTierMappingRule]

    def validate(self, item: RegionalStorageTierMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalStorageTierMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalStorageTierMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_storage_tier_mapping_validator() -> RegionalStorageTierMappingValidator:
    return RegionalStorageTierMappingValidator(
        rules=[RegionalStorageTierMappingDiscountRangeRule(min=0.5, max=1484.8), RegionalStorageTierMappingJobIdLengthRule(max_length=86400), RegionalStorageTierMappingLabelLengthRule(max_length=80), RegionalStorageTierMappingRequiredCodeRule(message="regional storage tier mapping needs a value"), RegionalStorageTierMappingGraceDaysRangeRule(min=120, max=1000)],
    )


class RegionalStorageTierMappingStore(Protocol):
    """Keeps regional storage tier mappings by code."""

    def find(self, code: str) -> RegionalStorageTierMapping | None: ...

    def save(self, item: RegionalStorageTierMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalStorageTierMapping]: ...


@dataclass
class MemoryRegionalStorageTierMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalStorageTierMapping]
    order: list[str]

    def find(self, code: str) -> RegionalStorageTierMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalStorageTierMapping) -> None:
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

    def list(self) -> list[RegionalStorageTierMapping]:
        out: list[RegionalStorageTierMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_storage_tier_mapping_store() -> RegionalStorageTierMappingStore:
    return MemoryRegionalStorageTierMappingStore(items={}, order=[])


@dataclass
class CachedRegionalStorageTierMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalStorageTierMappingStore
    entries: dict[str, RegionalStorageTierMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalStorageTierMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalStorageTierMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalStorageTierMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalStorageTierMapping]:
        return self.inner.list()


def new_cached_regional_storage_tier_mapping_store(
    inner: MemoryRegionalStorageTierMappingStore,
    ttl: int,
    clock: Clock,
) -> RegionalStorageTierMappingStore:
    return CachedRegionalStorageTierMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalStorageTierMappingQuery:
    """Selects regional storage tier mappings. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalStorageTierMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalStorageTierMapping]) -> list[RegionalStorageTierMapping]:
        matched: list[RegionalStorageTierMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_storage_tier_mappings(
    store: RegionalStorageTierMappingStore,
    query: RegionalStorageTierMappingQuery,
) -> list[RegionalStorageTierMapping]:
    return query.apply(store.list())


@dataclass
class RegionalStorageTierMappingView:
    """How screens and exports show a regional storage tier mapping."""

    code: str
    label_text: str
    window_days_text: str
    grace_days: str
    discount: str
    job_id: str
    status_label: str


def to_regional_storage_tier_mapping_view(item: RegionalStorageTierMapping) -> RegionalStorageTierMappingView:
    return RegionalStorageTierMappingView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 80),
        window_days_text=str(item.window_days),
        grace_days=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_storage_tier_mapping_views(
    items: list[RegionalStorageTierMapping],
) -> list[RegionalStorageTierMappingView]:
    views: list[RegionalStorageTierMappingView] = []
    for item in items:
        views.append(to_regional_storage_tier_mapping_view(item))
    return views


def sum_regional_storage_tier_mapping_view(view: RegionalStorageTierMappingView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_grace_days = int(view.grace_days)
    parsed_discount = float(view.discount)
    return float(parsed_window_days) + float(parsed_grace_days) + parsed_discount


@dataclass
class RegionalStorageTierMappingCoordinator:
    """Moves regional storage tier mappings through their life cycle and keeps a journal of what it did."""

    store: RegionalStorageTierMappingStore
    validator: RegionalStorageTierMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional storage tier mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalStorageTierMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional storage tier mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalStorageTierMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_regional_storage_tier_mapping_coordinator(
    store: RegionalStorageTierMappingStore,
    clock: Clock,
) -> RegionalStorageTierMappingCoordinator:
    return RegionalStorageTierMappingCoordinator(
        store=store,
        validator=default_regional_storage_tier_mapping_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_storage_tier_mapping_code(code: str) -> str:
    """Puts a regional storage tier mapping code in its canonical RSTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSTM-"):
        return clean
    return f"RSTM-{clean.replace(' ', '-')}"


def regional_storage_tier_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_regional_storage_tier_mapping(score: float) -> str:
    """Names the band a regional storage tier mapping score falls in."""
    if score < 20.9:
        return "watch"
    if score < 45.6:
        return "ok"
    if score < 80.2:
        return "elevated"
    if score < 83.0:
        return "critical"
    return "minimal"


def merge_regional_storage_tier_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_storage_tier_mappings_for_mapping(items: list[TieredStorageTierMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_storage_tier_mappings_from_mapping(
    items: list[TieredStorageTierMapping],
) -> list[RegionalStorageTierMapping]:
    out: list[RegionalStorageTierMapping] = []
    for item in items:
        derived = new_regional_storage_tier_mapping(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_regional_storage_tier_mapping(item: RegionalStorageTierMapping) -> float:
    return storage_tier_schedule_weight(5, True)
