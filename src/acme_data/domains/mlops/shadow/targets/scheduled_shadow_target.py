"""Scheduled shadow targets: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledShadowTargetStatus(StrEnum):
    """Where a scheduled shadow target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledShadowTarget:
    """A scheduled shadow target. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    accuracy: float
    cost: float
    job_id: str
    summary: str
    bytes_scanned: int
    sequence: int
    status: ScheduledShadowTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledShadowTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledShadowTargetStatus) -> bool:
        match self.status:
            case ScheduledShadowTargetStatus.OPEN:
                return next_ == ScheduledShadowTargetStatus.RESOLVED or next_ == ScheduledShadowTargetStatus.REOPENED
            case ScheduledShadowTargetStatus.IN_REVIEW:
                match next_:
                    case ScheduledShadowTargetStatus.REOPENED | ScheduledShadowTargetStatus.ARCHIVED:
                        return True
                return False
            case ScheduledShadowTargetStatus.RESOLVED:
                return next_ == ScheduledShadowTargetStatus.ARCHIVED
            case ScheduledShadowTargetStatus.REOPENED:
                match next_:
                    case ScheduledShadowTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledShadowTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled shadow target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.sequence) - float(self.bytes_scanned), 2)

    def copy(self) -> ScheduledShadowTarget:
        return ScheduledShadowTarget(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            cost=self.cost,
            job_id=self.job_id,
            summary=self.summary,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_shadow_target(code: str, label: str) -> ScheduledShadowTarget:
    """Starts a scheduled shadow target in status open."""
    return ScheduledShadowTarget(
        code=code,
        label=label,
        feature_name="",
        accuracy=0.0,
        cost=0.0,
        job_id="",
        summary="",
        bytes_scanned=0,
        sequence=0,
        status=ScheduledShadowTargetStatus.OPEN,
    )


class ScheduledShadowTargetRule(Protocol):
    """A rule a scheduled shadow target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledShadowTarget) -> list[str]: ...


@dataclass
class ScheduledShadowTargetCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledShadowTarget) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledShadowTargetCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledShadowTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledShadowTargetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledShadowTarget) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledShadowTargetValidator:
    """Runs every rule of a scheduled shadow target."""

    rules: list[ScheduledShadowTargetRule]

    def validate(self, item: ScheduledShadowTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledShadowTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledShadowTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_shadow_target_validator() -> ScheduledShadowTargetValidator:
    return ScheduledShadowTargetValidator(
        rules=[ScheduledShadowTargetCostRangeRule(min=6.7, max=4903.4), ScheduledShadowTargetCodePrefixRule(prefix="Q"), ScheduledShadowTargetSequenceRangeRule(min=255, max=3600)],
    )


class ScheduledShadowTargetStore(Protocol):
    """Keeps scheduled shadow targets by code."""

    def find(self, code: str) -> ScheduledShadowTarget | None: ...

    def save(self, item: ScheduledShadowTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledShadowTarget]: ...


@dataclass
class MemoryScheduledShadowTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledShadowTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledShadowTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledShadowTarget) -> None:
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

    def list(self) -> list[ScheduledShadowTarget]:
        out: list[ScheduledShadowTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_shadow_target_store() -> ScheduledShadowTargetStore:
    return MemoryScheduledShadowTargetStore(items={}, order=[])


@dataclass
class CachedScheduledShadowTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledShadowTargetStore
    entries: dict[str, ScheduledShadowTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledShadowTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledShadowTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledShadowTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledShadowTarget]:
        return self.inner.list()


def new_cached_scheduled_shadow_target_store(
    inner: MemoryScheduledShadowTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledShadowTargetStore:
    return CachedScheduledShadowTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledShadowTargetQuery:
    """Selects scheduled shadow targets. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledShadowTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledShadowTarget]) -> list[ScheduledShadowTarget]:
        matched: list[ScheduledShadowTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_shadow_targets(
    store: ScheduledShadowTargetStore,
    query: ScheduledShadowTargetQuery,
) -> list[ScheduledShadowTarget]:
    return query.apply(store.list())


@dataclass
class ScheduledShadowTargetView:
    """How screens and exports show a scheduled shadow target."""

    code: str
    label_text: str
    feature_name: str
    accuracy: str
    cost: str
    job_id: str
    summary: str
    bytes_scanned_text: str
    sequence: str
    status_label: str


def to_scheduled_shadow_target_view(item: ScheduledShadowTarget) -> ScheduledShadowTargetView:
    return ScheduledShadowTargetView(
        code=truncate(item.code, 40),
        label_text=item.label,
        feature_name=truncate(item.feature_name, 64),
        accuracy=format(item.accuracy, ".2f"),
        cost=format(item.cost, ".2f"),
        job_id=item.job_id,
        summary=item.summary,
        bytes_scanned_text=str(item.bytes_scanned),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_shadow_target_views(items: list[ScheduledShadowTarget]) -> list[ScheduledShadowTargetView]:
    views: list[ScheduledShadowTargetView] = []
    for item in items:
        views.append(to_scheduled_shadow_target_view(item))
    return views


def sum_scheduled_shadow_target_view(view: ScheduledShadowTargetView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_cost = float(view.cost)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_accuracy + parsed_cost + float(parsed_bytes_scanned)


def scheduled_shadow_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_scheduled_shadow_target_code(code: str) -> str:
    """Puts a scheduled shadow target code in its canonical SST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SST-"):
        return clean
    return f"SST-{clean.replace(' ', '-')}"


def probe_scheduled_shadow_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-shadow-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_shadow_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
