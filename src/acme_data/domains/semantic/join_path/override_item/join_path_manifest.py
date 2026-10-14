"""Join path manifests: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.budget.fallback_view_budget import fallback_view_budget_bucket
from acme_data.domains.semantic.view.budget.view_policy import ViewPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class JoinPathManifestStatus(StrEnum):
    """Where a join path manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class JoinPathManifest:
    """One join path manifest, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    maximum: float
    null_ratio: float
    active: bool
    title: str
    minimum: float
    status: JoinPathManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: JoinPathManifestStatus) -> bool:
        match self.status:
            case JoinPathManifestStatus.CREATED:
                return next_ == JoinPathManifestStatus.VALIDATED or next_ == JoinPathManifestStatus.RETIRED
            case JoinPathManifestStatus.VALIDATED:
                return next_ == JoinPathManifestStatus.PUBLISHED or next_ == JoinPathManifestStatus.RETIRED
            case JoinPathManifestStatus.PUBLISHED:
                match next_:
                    case JoinPathManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'join path manifest'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.null_ratio * self.drift, 2)

    def copy(self) -> JoinPathManifest:
        return JoinPathManifest(
            code=self.code,
            label=self.label,
            drift=self.drift,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            active=self.active,
            title=self.title,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_manifest(code: str, label: str) -> JoinPathManifest:
    """Starts a join path manifest in status created."""
    return JoinPathManifest(
        code=code,
        label=label,
        drift=0.0,
        maximum=0.0,
        null_ratio=0.0,
        active=False,
        title="",
        minimum=0.0,
        status=JoinPathManifestStatus.CREATED,
    )


class JoinPathManifestRule(Protocol):
    """A rule a join path manifest must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathManifest) -> list[str]: ...


@dataclass
class JoinPathManifestRequiredLabelRule:
    message: str

    def check(self, item: JoinPathManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathManifestRequiredTitleRule:
    message: str

    def check(self, item: JoinPathManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathManifestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathManifest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathManifestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathManifest) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class JoinPathManifestLabelLengthRule:
    max_length: int

    def check(self, item: JoinPathManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathManifestRequiredCodeRule:
    message: str

    def check(self, item: JoinPathManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathManifestValidator:
    """Runs every rule of a join path manifest."""

    rules: list[JoinPathManifestRule]

    def validate(self, item: JoinPathManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_manifest_validator() -> JoinPathManifestValidator:
    return JoinPathManifestValidator(
        rules=[JoinPathManifestRequiredLabelRule(message="join path manifest needs a value"), JoinPathManifestRequiredTitleRule(message="join path manifest needs a value"), JoinPathManifestMinimumRangeRule(min=3.5, max=1655.0), JoinPathManifestMaximumRangeRule(min=6.3, max=145.6), JoinPathManifestLabelLengthRule(max_length=255), JoinPathManifestRequiredCodeRule(message="join path manifest needs this field")],
    )


class JoinPathManifestStore(Protocol):
    """Keeps join path manifests by code."""

    def find(self, code: str) -> JoinPathManifest | None: ...

    def save(self, item: JoinPathManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathManifest]: ...


@dataclass
class MemoryJoinPathManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathManifest]
    order: list[str]

    def find(self, code: str) -> JoinPathManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathManifest) -> None:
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

    def list(self) -> list[JoinPathManifest]:
        out: list[JoinPathManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_manifest_store() -> JoinPathManifestStore:
    return MemoryJoinPathManifestStore(items={}, order=[])


@dataclass
class CachedJoinPathManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathManifestStore
    entries: dict[str, JoinPathManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathManifest]:
        return self.inner.list()


def new_cached_join_path_manifest_store(
    inner: MemoryJoinPathManifestStore,
    ttl: int,
    clock: Clock,
) -> JoinPathManifestStore:
    return CachedJoinPathManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathManifestQuery:
    """Selects join path manifests. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathManifest]) -> list[JoinPathManifest]:
        matched: list[JoinPathManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_manifests(store: JoinPathManifestStore, query: JoinPathManifestQuery) -> list[JoinPathManifest]:
    return query.apply(store.list())


@dataclass
class JoinPathManifestView:
    """How screens and exports show a join path manifest."""

    code_text: str
    label: str
    drift: str
    maximum: str
    null_ratio: str
    active: str
    title: str
    minimum: str
    status_label: str


def to_join_path_manifest_view(item: JoinPathManifest) -> JoinPathManifestView:
    return JoinPathManifestView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        drift=format(item.drift, ".2f"),
        maximum=format(item.maximum, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        title=truncate(item.title, 120),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_manifest_views(items: list[JoinPathManifest]) -> list[JoinPathManifestView]:
    views: list[JoinPathManifestView] = []
    for item in items:
        views.append(to_join_path_manifest_view(item))
    return views


def sum_join_path_manifest_view(view: JoinPathManifestView) -> float:
    parsed_drift = float(view.drift)
    parsed_maximum = float(view.maximum)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_drift + parsed_maximum + parsed_null_ratio


@dataclass
class JoinPathManifestManager:
    """Moves join path manifests through their life cycle and keeps a journal of what it did."""

    store: JoinPathManifestStore
    validator: JoinPathManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_join_path_manifest_manager(store: JoinPathManifestStore, clock: Clock) -> JoinPathManifestManager:
    return JoinPathManifestManager(
        store=store,
        validator=default_join_path_manifest_validator(),
        clock=clock,
        journal=[],
    )


def join_path_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_join_path_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_view_policies_for_manifest(items: list[ViewPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_join_path_manifests_from_policy(items: list[ViewPolicy]) -> list[JoinPathManifest]:
    out: list[JoinPathManifest] = []
    for item in items:
        derived = new_join_path_manifest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_join_path_manifest(item: JoinPathManifest) -> str:
    return fallback_view_budget_bucket(item.adjusted_load())
