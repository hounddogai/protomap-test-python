"""Rolling variant drafts: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.legacy_metric_exception.legacy_metric_exception import (
    LegacyMetricException,
    legacy_metric_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingVariantDraftStatus(StrEnum):
    """Where a rolling variant draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingVariantDraft:
    """The record of a rolling variant draft and its current status."""

    code: str
    label: str
    bytes_scanned: int
    channel: str
    description: str
    notes: str
    quantity: int
    status: RollingVariantDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingVariantDraftStatus) -> bool:
        match self.status:
            case RollingVariantDraftStatus.PROPOSED:
                match next_:
                    case RollingVariantDraftStatus.REJECTED | RollingVariantDraftStatus.WITHDRAWN:
                        return True
                return False
            case RollingVariantDraftStatus.APPROVED:
                match next_:
                    case RollingVariantDraftStatus.REJECTED:
                        return True
                return False
            case RollingVariantDraftStatus.REJECTED:
                return next_ == RollingVariantDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingVariantDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling variant draft'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.quantity) * float(self.bytes_scanned), 2)

    def copy(self) -> RollingVariantDraft:
        return RollingVariantDraft(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            description=self.description,
            notes=self.notes,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_variant_draft(code: str, label: str) -> RollingVariantDraft:
    """Starts a rolling variant draft in status proposed."""
    return RollingVariantDraft(
        code=code,
        label=label,
        bytes_scanned=0,
        channel="",
        description="",
        notes="",
        quantity=0,
        status=RollingVariantDraftStatus.PROPOSED,
    )


class RollingVariantDraftRule(Protocol):
    """A rule a rolling variant draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantDraft) -> list[str]: ...


@dataclass
class RollingVariantDraftChannelLengthRule:
    max_length: int

    def check(self, item: RollingVariantDraft) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantDraftAllowedNotesRule:
    allowed: list[str]

    def check(self, item: RollingVariantDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class RollingVariantDraftRequiredChannelRule:
    message: str

    def check(self, item: RollingVariantDraft) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingVariantDraftValidator:
    """Runs every rule of a rolling variant draft."""

    rules: list[RollingVariantDraftRule]

    def validate(self, item: RollingVariantDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingVariantDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_draft_validator() -> RollingVariantDraftValidator:
    return RollingVariantDraftValidator(
        rules=[RollingVariantDraftChannelLengthRule(max_length=80), RollingVariantDraftAllowedNotesRule(allowed=["fallback"]), RollingVariantDraftRequiredChannelRule(message="rolling variant draft needs this field")],
    )


class RollingVariantDraftStore(Protocol):
    """Keeps rolling variant drafts by code."""

    def find(self, code: str) -> RollingVariantDraft | None: ...

    def save(self, item: RollingVariantDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingVariantDraft]: ...


@dataclass
class MemoryRollingVariantDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingVariantDraft]
    order: list[str]

    def find(self, code: str) -> RollingVariantDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingVariantDraft) -> None:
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

    def list(self) -> list[RollingVariantDraft]:
        out: list[RollingVariantDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_variant_draft_store() -> RollingVariantDraftStore:
    return MemoryRollingVariantDraftStore(items={}, order=[])


@dataclass
class CachedRollingVariantDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingVariantDraftStore
    entries: dict[str, RollingVariantDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingVariantDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingVariantDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingVariantDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingVariantDraft]:
        return self.inner.list()


def new_cached_rolling_variant_draft_store(
    inner: MemoryRollingVariantDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingVariantDraftStore:
    return CachedRollingVariantDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingVariantDraftQuery:
    """Selects rolling variant drafts. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingVariantDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingVariantDraft]) -> list[RollingVariantDraft]:
        matched: list[RollingVariantDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_variant_drafts(
    store: RollingVariantDraftStore,
    query: RollingVariantDraftQuery,
) -> list[RollingVariantDraft]:
    return query.apply(store.list())


class RollingVariantDraftAdjuster(Protocol):
    """One step of the rolling variant draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingVariantDraft, value: float) -> float: ...


@dataclass
class PercentRollingVariantDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingVariantDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingVariantDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingVariantDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingVariantDraftBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: RollingVariantDraft, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapRollingVariantDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingVariantDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingVariantDraftEngine:
    """Runs the rolling variant draft steps in order and keeps a trace of each."""

    steps: list[RollingVariantDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingVariantDraft) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingVariantDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_variant_draft_engine(flags: Registry) -> RollingVariantDraftEngine:
    return RollingVariantDraftEngine(
        steps=[PercentRollingVariantDraftAdjuster(percent=-0.2), FlaggedRollingVariantDraftAdjuster(flags=flags, flag="rolling-variant-draft-scheduled", percent=-9.9), RollingVariantDraftBytesScannedOffsetAdjuster(weight=0.77), CapRollingVariantDraftAdjuster(cap=19641.0)],
        trace=[],
        floor=1.2,
        ceiling=75230.3,
    )


@dataclass
class RollingVariantDraftView:
    """How screens and exports show a rolling variant draft."""

    code_text: str
    label: str
    bytes_scanned: str
    channel: str
    description_text: str
    notes: str
    quantity: str
    status_label: str


def to_rolling_variant_draft_view(item: RollingVariantDraft) -> RollingVariantDraftView:
    return RollingVariantDraftView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 120),
        bytes_scanned=str(item.bytes_scanned),
        channel=item.channel,
        description_text=item.description,
        notes=item.notes,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_variant_draft_views(items: list[RollingVariantDraft]) -> list[RollingVariantDraftView]:
    views: list[RollingVariantDraftView] = []
    for item in items:
        views.append(to_rolling_variant_draft_view(item))
    return views


def sum_rolling_variant_draft_view(view: RollingVariantDraftView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_quantity = int(view.quantity)
    return float(parsed_bytes_scanned) + float(parsed_quantity)


def rolling_variant_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_rolling_variant_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-variant-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_variant_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_variant_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_legacy_metric_exceptions_for_draft(items: list[LegacyMetricException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_rolling_variant_drafts_from_exception(items: list[LegacyMetricException]) -> list[RollingVariantDraft]:
    out: list[RollingVariantDraft] = []
    for item in items:
        derived = new_rolling_variant_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_rolling_variant_draft(item: RollingVariantDraft) -> float:
    return legacy_metric_exception_weight(1, True)
