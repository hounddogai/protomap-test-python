"""Legacy schedule claims: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.window.global_parameter_threshold import GlobalParameterThreshold
from acme_data.domains.notebooks.parameter.window.pending_parameter_window import pending_parameter_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyScheduleClaimStatus(StrEnum):
    """Where a legacy schedule claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyScheduleClaim:
    """The record of a legacy schedule claim and its current status."""

    code: str
    title: str
    watermark: int
    quantity: int
    segment: str
    freshness_hours: int
    minimum: float
    batch_size: int
    status: LegacyScheduleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleClaimStatus) -> bool:
        match self.status:
            case LegacyScheduleClaimStatus.PROPOSED:
                return next_ == LegacyScheduleClaimStatus.WITHDRAWN
            case LegacyScheduleClaimStatus.APPROVED:
                return next_ == LegacyScheduleClaimStatus.REJECTED
            case LegacyScheduleClaimStatus.REJECTED:
                return next_ == LegacyScheduleClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyScheduleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.batch_size) + float(self.quantity), 2)

    def copy(self) -> LegacyScheduleClaim:
        return LegacyScheduleClaim(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            quantity=self.quantity,
            segment=self.segment,
            freshness_hours=self.freshness_hours,
            minimum=self.minimum,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_schedule_claim(code: str, title: str) -> LegacyScheduleClaim:
    """Starts a legacy schedule claim in status proposed."""
    return LegacyScheduleClaim(
        code=code,
        title=title,
        watermark=0,
        quantity=0,
        segment="",
        freshness_hours=0,
        minimum=0.0,
        batch_size=0,
        status=LegacyScheduleClaimStatus.PROPOSED,
    )


class LegacyScheduleClaimRule(Protocol):
    """A rule a legacy schedule claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleClaim) -> list[str]: ...


@dataclass
class LegacyScheduleClaimRequiredSegmentRule:
    message: str

    def check(self, item: LegacyScheduleClaim) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleClaimAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyScheduleClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class LegacyScheduleClaimSegmentLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleClaim) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleClaimCodePrefixRule:
    prefix: str

    def check(self, item: LegacyScheduleClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyScheduleClaimMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyScheduleClaim) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LegacyScheduleClaimValidator:
    """Runs every rule of a legacy schedule claim."""

    rules: list[LegacyScheduleClaimRule]

    def validate(self, item: LegacyScheduleClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyScheduleClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_claim_validator() -> LegacyScheduleClaimValidator:
    return LegacyScheduleClaimValidator(
        rules=[LegacyScheduleClaimRequiredSegmentRule(message="legacy schedule claim needs a value"), LegacyScheduleClaimAllowedTitleRule(allowed=["scheduled", "fallback", "scheduled"]), LegacyScheduleClaimSegmentLengthRule(max_length=80), LegacyScheduleClaimCodePrefixRule(prefix="REF"), LegacyScheduleClaimMinimumRangeRule(min=0.3, max=3085.4)],
    )


class LegacyScheduleClaimStore(Protocol):
    """Keeps legacy schedule claims by code."""

    def find(self, code: str) -> LegacyScheduleClaim | None: ...

    def save(self, item: LegacyScheduleClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleClaim]: ...


@dataclass
class MemoryLegacyScheduleClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleClaim]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleClaim) -> None:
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

    def list(self) -> list[LegacyScheduleClaim]:
        out: list[LegacyScheduleClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_claim_store() -> LegacyScheduleClaimStore:
    return MemoryLegacyScheduleClaimStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleClaimStore
    entries: dict[str, LegacyScheduleClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleClaim]:
        return self.inner.list()


def new_cached_legacy_schedule_claim_store(
    inner: MemoryLegacyScheduleClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleClaimStore:
    return CachedLegacyScheduleClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleClaimQuery:
    """Selects legacy schedule claims. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleClaim]) -> list[LegacyScheduleClaim]:
        matched: list[LegacyScheduleClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_claims(
    store: LegacyScheduleClaimStore,
    query: LegacyScheduleClaimQuery,
) -> list[LegacyScheduleClaim]:
    return query.apply(store.list())


@dataclass
class LegacyScheduleClaimView:
    """How screens and exports show a legacy schedule claim."""

    code_text: str
    title: str
    watermark_text: str
    quantity_text: str
    segment_text: str
    freshness_hours: str
    minimum: str
    batch_size: str
    status_label: str


def to_legacy_schedule_claim_view(item: LegacyScheduleClaim) -> LegacyScheduleClaimView:
    return LegacyScheduleClaimView(
        code_text=item.code,
        title=item.title,
        watermark_text=str(item.watermark),
        quantity_text=str(item.quantity),
        segment_text=item.segment,
        freshness_hours=str(item.freshness_hours),
        minimum=format(item.minimum, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_schedule_claim_views(items: list[LegacyScheduleClaim]) -> list[LegacyScheduleClaimView]:
    views: list[LegacyScheduleClaimView] = []
    for item in items:
        views.append(to_legacy_schedule_claim_view(item))
    return views


def sum_legacy_schedule_claim_view(view: LegacyScheduleClaimView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_watermark) + float(parsed_quantity) + float(parsed_freshness_hours)


def classify_legacy_schedule_claim(score: float) -> str:
    """Names the band a legacy schedule claim score falls in."""
    if score < 8.4:
        return "low"
    if score < 13.6:
        return "critical"
    if score < 43.3:
        return "elevated"
    return "ok"


def merge_legacy_schedule_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_schedule_claim_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_legacy_schedule_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-schedule-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_parameter_thresholds_for_claim(items: list[GlobalParameterThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_schedule_claims_from_threshold(
    items: list[GlobalParameterThreshold],
) -> list[LegacyScheduleClaim]:
    out: list[LegacyScheduleClaim] = []
    for item in items:
        derived = new_legacy_schedule_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_legacy_schedule_claim(item: LegacyScheduleClaim) -> float:
    return pending_parameter_window_weight(1, True)
