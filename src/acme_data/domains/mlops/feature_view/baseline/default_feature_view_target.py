"""Default feature view targets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultFeatureViewTargetStatus(StrEnum):
    """Where a default feature view target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultFeatureViewTarget:
    """A default feature view target. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    tags: list[str]
    dataset_id: str
    job_id: str
    expires_at: int
    window_days: int
    segment: str
    status: DefaultFeatureViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewTargetStatus) -> bool:
        match self.status:
            case DefaultFeatureViewTargetStatus.PROPOSED:
                return next_ == DefaultFeatureViewTargetStatus.REJECTED or next_ == DefaultFeatureViewTargetStatus.WITHDRAWN
            case DefaultFeatureViewTargetStatus.APPROVED:
                match next_:
                    case DefaultFeatureViewTargetStatus.REJECTED:
                        return True
                return False
            case DefaultFeatureViewTargetStatus.REJECTED:
                match next_:
                    case DefaultFeatureViewTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultFeatureViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'default feature view target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.expires_at) + float(self.window_days), 2)

    def copy(self) -> DefaultFeatureViewTarget:
        return DefaultFeatureViewTarget(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            tags=self.tags,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            expires_at=self.expires_at,
            window_days=self.window_days,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_feature_view_target(code: str, name: str) -> DefaultFeatureViewTarget:
    """Starts a default feature view target in status proposed."""
    return DefaultFeatureViewTarget(
        code=code,
        name=name,
        external_ref="",
        tags=[],
        dataset_id="",
        job_id="",
        expires_at=0,
        window_days=0,
        segment="",
        status=DefaultFeatureViewTargetStatus.PROPOSED,
    )


class DefaultFeatureViewTargetRule(Protocol):
    """A rule a default feature view target must pass. Check returns its problems, or none."""

    def check(self, item: DefaultFeatureViewTarget) -> list[str]: ...


@dataclass
class DefaultFeatureViewTargetRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultFeatureViewTarget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultFeatureViewTargetNameLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewTargetAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultFeatureViewTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class DefaultFeatureViewTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewTargetCodePrefixRule:
    prefix: str

    def check(self, item: DefaultFeatureViewTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultFeatureViewTargetValidator:
    """Runs every rule of a default feature view target."""

    rules: list[DefaultFeatureViewTargetRule]

    def validate(self, item: DefaultFeatureViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultFeatureViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultFeatureViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_feature_view_target_validator() -> DefaultFeatureViewTargetValidator:
    return DefaultFeatureViewTargetValidator(
        rules=[DefaultFeatureViewTargetRequiredExternalRefRule(message="default feature view target needs this field"), DefaultFeatureViewTargetNameLengthRule(max_length=64), DefaultFeatureViewTargetAllowedNameRule(allowed=["rolling", "global"]), DefaultFeatureViewTargetDatasetIdLengthRule(max_length=255), DefaultFeatureViewTargetCodePrefixRule(prefix="X")],
    )


class DefaultFeatureViewTargetStore(Protocol):
    """Keeps default feature view targets by code."""

    def find(self, code: str) -> DefaultFeatureViewTarget | None: ...

    def save(self, item: DefaultFeatureViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewTarget]: ...


@dataclass
class MemoryDefaultFeatureViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewTarget]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewTarget) -> None:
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

    def list(self) -> list[DefaultFeatureViewTarget]:
        out: list[DefaultFeatureViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_target_store() -> DefaultFeatureViewTargetStore:
    return MemoryDefaultFeatureViewTargetStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewTargetStore
    entries: dict[str, DefaultFeatureViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewTarget]:
        return self.inner.list()


def new_cached_default_feature_view_target_store(
    inner: MemoryDefaultFeatureViewTargetStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewTargetStore:
    return CachedDefaultFeatureViewTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewTargetQuery:
    """Selects default feature view targets. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewTarget]) -> list[DefaultFeatureViewTarget]:
        matched: list[DefaultFeatureViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_targets(
    store: DefaultFeatureViewTargetStore,
    query: DefaultFeatureViewTargetQuery,
) -> list[DefaultFeatureViewTarget]:
    return query.apply(store.list())


@dataclass
class DefaultFeatureViewTargetReport:
    """Totals of default feature view targets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_feature_view_target_report(
    title: str,
    items: list[DefaultFeatureViewTarget],
    clock: Clock,
) -> DefaultFeatureViewTargetReport:
    groups: dict[str, list[DefaultFeatureViewTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultFeatureViewTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return DefaultFeatureViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultFeatureViewTargetCoordinator:
    """Moves default feature view targets through their life cycle and keeps a journal of what it did."""

    store: DefaultFeatureViewTargetStore
    validator: DefaultFeatureViewTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default feature view target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultFeatureViewTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default feature view target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultFeatureViewTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_feature_view_target_coordinator(
    store: DefaultFeatureViewTargetStore,
    clock: Clock,
) -> DefaultFeatureViewTargetCoordinator:
    return DefaultFeatureViewTargetCoordinator(
        store=store,
        validator=default_default_feature_view_target_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_feature_view_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_feature_view_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_feature_view_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13275.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_feature_view_target(score: float) -> str:
    """Names the band a default feature view target score falls in."""
    if score < 3.3:
        return "critical"
    if score < 15.6:
        return "minimal"
    if score < 87.6:
        return "elevated"
    return "ok"
