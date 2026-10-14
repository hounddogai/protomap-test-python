"""Global exposure thresholds: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.cycle.fallback_exposure_threshold import (
    fallback_exposure_threshold_weight,
)
from acme_data.domains.experimentation.exposure.cycle.rolling_exposure_cycle import RollingExposureCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalExposureThresholdStatus(StrEnum):
    """Where a global exposure threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalExposureThreshold:
    """A global exposure threshold. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    discount: float
    schema_version: int
    limit: int
    tags: list[str]
    null_ratio: float
    attributes: dict[str, str]
    capacity: int
    status: GlobalExposureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExposureThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalExposureThresholdStatus) -> bool:
        match self.status:
            case GlobalExposureThresholdStatus.PROPOSED:
                return next_ == GlobalExposureThresholdStatus.APPROVED or next_ == GlobalExposureThresholdStatus.WITHDRAWN
            case GlobalExposureThresholdStatus.APPROVED:
                match next_:
                    case GlobalExposureThresholdStatus.REJECTED:
                        return True
                return False
            case GlobalExposureThresholdStatus.REJECTED:
                match next_:
                    case GlobalExposureThresholdStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExposureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global exposure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.schema_version) + float(self.limit), 2)

    def copy(self) -> GlobalExposureThreshold:
        return GlobalExposureThreshold(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            discount=self.discount,
            schema_version=self.schema_version,
            limit=self.limit,
            tags=self.tags,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_exposure_threshold(code: str, label: str) -> GlobalExposureThreshold:
    """Starts a global exposure threshold in status proposed."""
    return GlobalExposureThreshold(
        code=code,
        label=label,
        minimum=0.0,
        discount=0.0,
        schema_version=0,
        limit=0,
        tags=[],
        null_ratio=0.0,
        attributes={},
        capacity=0,
        status=GlobalExposureThresholdStatus.PROPOSED,
    )


class GlobalExposureThresholdRule(Protocol):
    """A rule a global exposure threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExposureThreshold) -> list[str]: ...


@dataclass
class GlobalExposureThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalExposureThresholdCodeLengthRule:
    max_length: int

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExposureThresholdLabelLengthRule:
    max_length: int

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExposureThresholdSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GlobalExposureThresholdMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class GlobalExposureThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalExposureThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class GlobalExposureThresholdValidator:
    """Runs every rule of a global exposure threshold."""

    rules: list[GlobalExposureThresholdRule]

    def validate(self, item: GlobalExposureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExposureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExposureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_exposure_threshold_validator() -> GlobalExposureThresholdValidator:
    return GlobalExposureThresholdValidator(
        rules=[GlobalExposureThresholdTagsLimitRule(max_count=120, banned=["fallback"]), GlobalExposureThresholdCodeLengthRule(max_length=120), GlobalExposureThresholdLabelLengthRule(max_length=1000), GlobalExposureThresholdSchemaVersionRangeRule(min=16, max=1000), GlobalExposureThresholdMinimumRangeRule(min=0.6, max=4721.3), GlobalExposureThresholdAllowedLabelRule(allowed=[])],
    )


class GlobalExposureThresholdStore(Protocol):
    """Keeps global exposure thresholds by code."""

    def find(self, code: str) -> GlobalExposureThreshold | None: ...

    def save(self, item: GlobalExposureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExposureThreshold]: ...


@dataclass
class MemoryGlobalExposureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExposureThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalExposureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExposureThreshold) -> None:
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

    def list(self) -> list[GlobalExposureThreshold]:
        out: list[GlobalExposureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_exposure_threshold_store() -> GlobalExposureThresholdStore:
    return MemoryGlobalExposureThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalExposureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExposureThresholdStore
    entries: dict[str, GlobalExposureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExposureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExposureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExposureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExposureThreshold]:
        return self.inner.list()


def new_cached_global_exposure_threshold_store(
    inner: MemoryGlobalExposureThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalExposureThresholdStore:
    return CachedGlobalExposureThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExposureThresholdQuery:
    """Selects global exposure thresholds. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExposureThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExposureThreshold]) -> list[GlobalExposureThreshold]:
        matched: list[GlobalExposureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_exposure_thresholds(
    store: GlobalExposureThresholdStore,
    query: GlobalExposureThresholdQuery,
) -> list[GlobalExposureThreshold]:
    return query.apply(store.list())


@dataclass
class GlobalExposureThresholdView:
    """How screens and exports show a global exposure threshold."""

    code_text: str
    label: str
    minimum: str
    discount: str
    schema_version: str
    limit: str
    null_ratio: str
    capacity: str
    status_label: str


def to_global_exposure_threshold_view(item: GlobalExposureThreshold) -> GlobalExposureThresholdView:
    return GlobalExposureThresholdView(
        code_text=truncate(item.code, 40),
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        schema_version=str(item.schema_version),
        limit=str(item.limit),
        null_ratio=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_global_exposure_threshold_views(items: list[GlobalExposureThreshold]) -> list[GlobalExposureThresholdView]:
    views: list[GlobalExposureThresholdView] = []
    for item in items:
        views.append(to_global_exposure_threshold_view(item))
    return views


def sum_global_exposure_threshold_view(view: GlobalExposureThresholdView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    parsed_schema_version = int(view.schema_version)
    return parsed_minimum + parsed_discount + float(parsed_schema_version)


@dataclass
class GlobalExposureThresholdDesk:
    """Moves global exposure thresholds through their life cycle and keeps a journal of what it did."""

    store: GlobalExposureThresholdStore
    validator: GlobalExposureThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global exposure threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExposureThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global exposure threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExposureThresholdStatus.WITHDRAWN)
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


def new_global_exposure_threshold_desk(
    store: GlobalExposureThresholdStore,
    clock: Clock,
) -> GlobalExposureThresholdDesk:
    return GlobalExposureThresholdDesk(
        store=store,
        validator=default_global_exposure_threshold_validator(),
        clock=clock,
        journal=[],
    )


def probe_global_exposure_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-exposure-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_exposure_threshold_code(code: str) -> str:
    """Puts a global exposure threshold code in its canonical GET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GET-"):
        return clean
    return f"GET-{clean.replace(' ', '-')}"


def global_exposure_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_rolling_exposure_cycles_for_threshold(items: list[RollingExposureCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_exposure_thresholds_from_cycle(
    items: list[RollingExposureCycle],
) -> list[GlobalExposureThreshold]:
    out: list[GlobalExposureThreshold] = []
    for item in items:
        derived = new_global_exposure_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_global_exposure_threshold(item: GlobalExposureThreshold) -> float:
    return fallback_exposure_threshold_weight(3, True)
