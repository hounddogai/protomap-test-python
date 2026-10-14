"""Masking rule snapshots: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.audit.purpose_audit import PurposeAudit
from acme_data.domains.governance.purpose.audit.strict_purpose_batch import classify_strict_purpose_batch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class MaskingRuleSnapshotStatus(StrEnum):
    """Where a masking rule snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MaskingRuleSnapshot:
    """A masking rule snapshot as the masking rule team keeps it."""

    code: str
    name: str
    title: str
    window_days: int
    minimum: float
    timezone: str
    floor_value: float
    status: MaskingRuleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleSnapshotStatus) -> bool:
        match self.status:
            case MaskingRuleSnapshotStatus.REQUESTED:
                return next_ == MaskingRuleSnapshotStatus.GRANTED or next_ == MaskingRuleSnapshotStatus.REVOKED
            case MaskingRuleSnapshotStatus.GRANTED:
                return next_ == MaskingRuleSnapshotStatus.REVOKED or next_ == MaskingRuleSnapshotStatus.EXPIRED
            case MaskingRuleSnapshotStatus.REVOKED:
                match next_:
                    case MaskingRuleSnapshotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'masking rule snapshot'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.window_days) * self.floor_value, 2)

    def copy(self) -> MaskingRuleSnapshot:
        return MaskingRuleSnapshot(
            code=self.code,
            name=self.name,
            title=self.title,
            window_days=self.window_days,
            minimum=self.minimum,
            timezone=self.timezone,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_snapshot(code: str, name: str) -> MaskingRuleSnapshot:
    """Starts a masking rule snapshot in status requested."""
    return MaskingRuleSnapshot(
        code=code,
        name=name,
        title="",
        window_days=0,
        minimum=0.0,
        timezone="",
        floor_value=0.0,
        status=MaskingRuleSnapshotStatus.REQUESTED,
    )


class MaskingRuleSnapshotRule(Protocol):
    """A rule a masking rule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleSnapshot) -> list[str]: ...


@dataclass
class MaskingRuleSnapshotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleSnapshot) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: MaskingRuleSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleSnapshotValidator:
    """Runs every rule of a masking rule snapshot."""

    rules: list[MaskingRuleSnapshotRule]

    def validate(self, item: MaskingRuleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_snapshot_validator() -> MaskingRuleSnapshotValidator:
    return MaskingRuleSnapshotValidator(
        rules=[MaskingRuleSnapshotFloorValueRangeRule(min=4.5, max=3749.0), MaskingRuleSnapshotTitleLengthRule(max_length=3600), MaskingRuleSnapshotCodePrefixRule(prefix="Q")],
    )


class MaskingRuleSnapshotStore(Protocol):
    """Keeps masking rule snapshots by code."""

    def find(self, code: str) -> MaskingRuleSnapshot | None: ...

    def save(self, item: MaskingRuleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleSnapshot]: ...


@dataclass
class MemoryMaskingRuleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleSnapshot]
    order: list[str]

    def find(self, code: str) -> MaskingRuleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleSnapshot) -> None:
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

    def list(self) -> list[MaskingRuleSnapshot]:
        out: list[MaskingRuleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_snapshot_store() -> MaskingRuleSnapshotStore:
    return MemoryMaskingRuleSnapshotStore(items={}, order=[])


@dataclass
class CachedMaskingRuleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleSnapshotStore
    entries: dict[str, MaskingRuleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleSnapshot]:
        return self.inner.list()


def new_cached_masking_rule_snapshot_store(
    inner: MemoryMaskingRuleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleSnapshotStore:
    return CachedMaskingRuleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleSnapshotQuery:
    """Selects masking rule snapshots. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleSnapshot]) -> list[MaskingRuleSnapshot]:
        matched: list[MaskingRuleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_snapshots(
    store: MaskingRuleSnapshotStore,
    query: MaskingRuleSnapshotQuery,
) -> list[MaskingRuleSnapshot]:
    return query.apply(store.list())


@dataclass
class MaskingRuleSnapshotView:
    """How screens and exports show a masking rule snapshot."""

    code_text: str
    name: str
    title_text: str
    window_days: str
    minimum: str
    timezone: str
    floor_value: str
    status_label: str


def to_masking_rule_snapshot_view(item: MaskingRuleSnapshot) -> MaskingRuleSnapshotView:
    return MaskingRuleSnapshotView(
        code_text=item.code,
        name=truncate(item.name, 80),
        title_text=item.title,
        window_days=str(item.window_days),
        minimum=format(item.minimum, ".2f"),
        timezone=truncate(item.timezone, 120),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_snapshot_views(items: list[MaskingRuleSnapshot]) -> list[MaskingRuleSnapshotView]:
    views: list[MaskingRuleSnapshotView] = []
    for item in items:
        views.append(to_masking_rule_snapshot_view(item))
    return views


def sum_masking_rule_snapshot_view(view: MaskingRuleSnapshotView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_minimum = float(view.minimum)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_window_days) + parsed_minimum + parsed_floor_value


def masking_rule_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_masking_rule_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_masking_rule_snapshot(score: float) -> str:
    """Names the band a masking rule snapshot score falls in."""
    if score < 36.9:
        return "high"
    if score < 54.7:
        return "minimal"
    if score < 74.6:
        return "elevated"
    if score < 82.8:
        return "critical"
    return "low"


def masking_rule_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_purpose_audits_for_snapshot(items: list[PurposeAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_masking_rule_snapshots_from_audit(items: list[PurposeAudit]) -> list[MaskingRuleSnapshot]:
    out: list[MaskingRuleSnapshot] = []
    for item in items:
        derived = new_masking_rule_snapshot(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_masking_rule_snapshot(item: MaskingRuleSnapshot) -> str:
    return classify_strict_purpose_batch(item.weighted_exposure())
