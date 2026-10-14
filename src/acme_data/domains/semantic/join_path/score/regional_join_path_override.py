"""Regional join path overrides: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_variance.cache_entry_adjustment import (
    CacheEntryAdjustment,
    normalize_cache_entry_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalJoinPathOverrideStatus(StrEnum):
    """Where a regional join path override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalJoinPathOverride:
    """The record of a regional join path override and its current status."""

    code: str
    name: str
    description: str
    drift: float
    ceiling: float
    status: RegionalJoinPathOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalJoinPathOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalJoinPathOverrideStatus) -> bool:
        match self.status:
            case RegionalJoinPathOverrideStatus.PROPOSED:
                return next_ == RegionalJoinPathOverrideStatus.REJECTED
            case RegionalJoinPathOverrideStatus.APPROVED:
                match next_:
                    case RegionalJoinPathOverrideStatus.REJECTED | RegionalJoinPathOverrideStatus.WITHDRAWN:
                        return True
                return False
            case RegionalJoinPathOverrideStatus.REJECTED:
                match next_:
                    case RegionalJoinPathOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalJoinPathOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional join path override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional join path override'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.drift - self.ceiling, 2)

    def copy(self) -> RegionalJoinPathOverride:
        return RegionalJoinPathOverride(
            code=self.code,
            name=self.name,
            description=self.description,
            drift=self.drift,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_join_path_override(code: str, name: str) -> RegionalJoinPathOverride:
    """Starts a regional join path override in status proposed."""
    return RegionalJoinPathOverride(
        code=code,
        name=name,
        description="",
        drift=0.0,
        ceiling=0.0,
        status=RegionalJoinPathOverrideStatus.PROPOSED,
    )


class RegionalJoinPathOverrideRule(Protocol):
    """A rule a regional join path override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalJoinPathOverride) -> list[str]: ...


@dataclass
class RegionalJoinPathOverrideCodePrefixRule:
    prefix: str

    def check(self, item: RegionalJoinPathOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalJoinPathOverrideCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RegionalJoinPathOverride) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RegionalJoinPathOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalJoinPathOverride) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalJoinPathOverrideValidator:
    """Runs every rule of a regional join path override."""

    rules: list[RegionalJoinPathOverrideRule]

    def validate(self, item: RegionalJoinPathOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalJoinPathOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalJoinPathOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_join_path_override_validator() -> RegionalJoinPathOverrideValidator:
    return RegionalJoinPathOverrideValidator(
        rules=[RegionalJoinPathOverrideCodePrefixRule(prefix="Q"), RegionalJoinPathOverrideCeilingRangeRule(min=4.2, max=1489.3), RegionalJoinPathOverrideDriftRangeRule(min=6.9, max=1385.1)],
    )


class RegionalJoinPathOverrideStore(Protocol):
    """Keeps regional join path overrides by code."""

    def find(self, code: str) -> RegionalJoinPathOverride | None: ...

    def save(self, item: RegionalJoinPathOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalJoinPathOverride]: ...


@dataclass
class MemoryRegionalJoinPathOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalJoinPathOverride]
    order: list[str]

    def find(self, code: str) -> RegionalJoinPathOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalJoinPathOverride) -> None:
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

    def list(self) -> list[RegionalJoinPathOverride]:
        out: list[RegionalJoinPathOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_join_path_override_store() -> RegionalJoinPathOverrideStore:
    return MemoryRegionalJoinPathOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalJoinPathOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalJoinPathOverrideStore
    entries: dict[str, RegionalJoinPathOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalJoinPathOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalJoinPathOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalJoinPathOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalJoinPathOverride]:
        return self.inner.list()


def new_cached_regional_join_path_override_store(
    inner: MemoryRegionalJoinPathOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalJoinPathOverrideStore:
    return CachedRegionalJoinPathOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalJoinPathOverrideQuery:
    """Selects regional join path overrides. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalJoinPathOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalJoinPathOverride]) -> list[RegionalJoinPathOverride]:
        matched: list[RegionalJoinPathOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_join_path_overrides(
    store: RegionalJoinPathOverrideStore,
    query: RegionalJoinPathOverrideQuery,
) -> list[RegionalJoinPathOverride]:
    return query.apply(store.list())


@dataclass
class RegionalJoinPathOverrideView:
    """How screens and exports show a regional join path override."""

    code_text: str
    name: str
    description: str
    drift: str
    ceiling: str
    status_label: str


def to_regional_join_path_override_view(item: RegionalJoinPathOverride) -> RegionalJoinPathOverrideView:
    return RegionalJoinPathOverrideView(
        code_text=item.code,
        name=item.name,
        description=truncate(item.description, 40),
        drift=format(item.drift, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_join_path_override_views(
    items: list[RegionalJoinPathOverride],
) -> list[RegionalJoinPathOverrideView]:
    views: list[RegionalJoinPathOverrideView] = []
    for item in items:
        views.append(to_regional_join_path_override_view(item))
    return views


def sum_regional_join_path_override_view(view: RegionalJoinPathOverrideView) -> float:
    parsed_drift = float(view.drift)
    parsed_ceiling = float(view.ceiling)
    return parsed_drift + parsed_ceiling


@dataclass
class RegionalJoinPathOverrideManager:
    """Moves regional join path overrides through their life cycle and keeps a journal of what it did."""

    store: RegionalJoinPathOverrideStore
    validator: RegionalJoinPathOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalJoinPathOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalJoinPathOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_regional_join_path_override_manager(
    store: RegionalJoinPathOverrideStore,
    clock: Clock,
) -> RegionalJoinPathOverrideManager:
    return RegionalJoinPathOverrideManager(
        store=store,
        validator=default_regional_join_path_override_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_join_path_override(score: float) -> str:
    """Names the band a regional join path override score falls in."""
    if score < 38.2:
        return "ok"
    if score < 76.1:
        return "elevated"
    return "minimal"


def probe_regional_join_path_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-join-path-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cache_entry_adjustments_for_override(items: list[CacheEntryAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_regional_join_path_overrides_from_adjustment(
    items: list[CacheEntryAdjustment],
) -> list[RegionalJoinPathOverride]:
    out: list[RegionalJoinPathOverride] = []
    for item in items:
        derived = new_regional_join_path_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_regional_join_path_override(item: RegionalJoinPathOverride) -> str:
    return normalize_cache_entry_adjustment_code(item.code)
