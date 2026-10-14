"""Legacy check run segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LegacyCheckRunSegmentStatus(StrEnum):
    """Where a legacy check run segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyCheckRunSegment:
    """One legacy check run segment, with what the planners need to act on it."""

    code: str
    label: str
    amount: float
    active: bool
    source: str
    visible: bool
    margin: float
    rate: float
    contact_email: str
    limit: int
    approved: bool
    status: LegacyCheckRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunSegmentStatus) -> bool:
        match self.status:
            case LegacyCheckRunSegmentStatus.CREATED:
                return next_ == LegacyCheckRunSegmentStatus.RETIRED
            case LegacyCheckRunSegmentStatus.VALIDATED:
                return next_ == LegacyCheckRunSegmentStatus.PUBLISHED or next_ == LegacyCheckRunSegmentStatus.RETIRED
            case LegacyCheckRunSegmentStatus.PUBLISHED:
                return next_ == LegacyCheckRunSegmentStatus.RETIRED
        return False

    def move_to(self, next_: LegacyCheckRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.limit) * self.amount, 2)

    def copy(self) -> LegacyCheckRunSegment:
        return LegacyCheckRunSegment(
            code=self.code,
            label=self.label,
            amount=self.amount,
            active=self.active,
            source=self.source,
            visible=self.visible,
            margin=self.margin,
            rate=self.rate,
            contact_email=self.contact_email,
            limit=self.limit,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_check_run_segment(code: str, label: str) -> LegacyCheckRunSegment:
    """Starts a legacy check run segment in status created."""
    return LegacyCheckRunSegment(
        code=code,
        label=label,
        amount=0.0,
        active=False,
        source="",
        visible=False,
        margin=0.0,
        rate=0.0,
        contact_email="",
        limit=0,
        approved=False,
        status=LegacyCheckRunSegmentStatus.CREATED,
    )


class LegacyCheckRunSegmentRule(Protocol):
    """A rule a legacy check run segment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunSegment) -> list[str]: ...


@dataclass
class LegacyCheckRunSegmentRequiredLabelRule:
    message: str

    def check(self, item: LegacyCheckRunSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunSegmentSourceLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunSegment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunSegmentContactEmailLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunSegment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunSegmentValidator:
    """Runs every rule of a legacy check run segment."""

    rules: list[LegacyCheckRunSegmentRule]

    def validate(self, item: LegacyCheckRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCheckRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_segment_validator() -> LegacyCheckRunSegmentValidator:
    return LegacyCheckRunSegmentValidator(
        rules=[LegacyCheckRunSegmentRequiredLabelRule(message="legacy check run segment needs this field"), LegacyCheckRunSegmentSourceLengthRule(max_length=255), LegacyCheckRunSegmentContactEmailLengthRule(max_length=80)],
    )


class LegacyCheckRunSegmentStore(Protocol):
    """Keeps legacy check run segments by code."""

    def find(self, code: str) -> LegacyCheckRunSegment | None: ...

    def save(self, item: LegacyCheckRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunSegment]: ...


@dataclass
class MemoryLegacyCheckRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunSegment]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunSegment) -> None:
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

    def list(self) -> list[LegacyCheckRunSegment]:
        out: list[LegacyCheckRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_segment_store() -> LegacyCheckRunSegmentStore:
    return MemoryLegacyCheckRunSegmentStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunSegmentStore
    entries: dict[str, LegacyCheckRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunSegment]:
        return self.inner.list()


def new_cached_legacy_check_run_segment_store(
    inner: MemoryLegacyCheckRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunSegmentStore:
    return CachedLegacyCheckRunSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunSegmentQuery:
    """Selects legacy check run segments. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunSegment]) -> list[LegacyCheckRunSegment]:
        matched: list[LegacyCheckRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_segments(
    store: LegacyCheckRunSegmentStore,
    query: LegacyCheckRunSegmentQuery,
) -> list[LegacyCheckRunSegment]:
    return query.apply(store.list())


class LegacyCheckRunSegmentFactor(Protocol):
    """One step of the legacy check run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float: ...


@dataclass
class FlaggedLegacyCheckRunSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyCheckRunSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceLegacyCheckRunSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyCheckRunSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyCheckRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyCheckRunSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCheckRunSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCheckRunSegmentEngine:
    """Runs the legacy check run segment steps in order and keeps a trace of each."""

    steps: list[LegacyCheckRunSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyCheckRunSegment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCheckRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_check_run_segment_engine(flags: Registry) -> LegacyCheckRunSegmentEngine:
    return LegacyCheckRunSegmentEngine(
        steps=[FlaggedLegacyCheckRunSegmentAdjuster(flags=flags, flag="legacy-check-run-segment-default", percent=3.0), MinimumLegacyCheckRunSegmentAdjuster(minimum=36.4), SourceLegacyCheckRunSegmentAdjuster(factors={"north": 1.27}), RoundingLegacyCheckRunSegmentAdjuster(step=0.1), CapLegacyCheckRunSegmentAdjuster(cap=9889.0), PercentLegacyCheckRunSegmentAdjuster(percent=21.8)],
        trace=[],
        floor=4.7,
        ceiling=66782.6,
    )


@dataclass
class LegacyCheckRunSegmentView:
    """How screens and exports show a legacy check run segment."""

    code: str
    label_text: str
    amount: str
    active_text: str
    source: str
    visible: str
    margin_text: str
    rate: str
    contact_email: str
    limit: str
    approved: str
    status_label: str


def to_legacy_check_run_segment_view(item: LegacyCheckRunSegment) -> LegacyCheckRunSegmentView:
    return LegacyCheckRunSegmentView(
        code=item.code,
        label_text=item.label,
        amount=format(item.amount, ".2f"),
        active_text=f"{item.active}",
        source=item.source,
        visible=f"{item.visible}",
        margin_text=format(item.margin, ".2f"),
        rate=format(item.rate, ".2f"),
        contact_email=item.contact_email,
        limit=str(item.limit),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_check_run_segment_views(items: list[LegacyCheckRunSegment]) -> list[LegacyCheckRunSegmentView]:
    views: list[LegacyCheckRunSegmentView] = []
    for item in items:
        views.append(to_legacy_check_run_segment_view(item))
    return views


def sum_legacy_check_run_segment_view(view: LegacyCheckRunSegmentView) -> float:
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin_text)
    parsed_rate = float(view.rate)
    return parsed_amount + parsed_margin + parsed_rate


def legacy_check_run_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83734.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83734.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_check_run_segment(score: float) -> str:
    """Names the band a legacy check run segment score falls in."""
    if score < 17.5:
        return "minimal"
    if score < 17.9:
        return "high"
    if score < 62.6:
        return "ok"
    if score < 74.5:
        return "critical"
    return "elevated"


def legacy_check_run_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_check_run_segment_code(code: str) -> str:
    """Puts a legacy check run segment code in its canonical LCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRS-"):
        return clean
    return f"LCRS-{clean.replace(' ', '-')}"
