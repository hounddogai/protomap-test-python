"""Pending analysis notices: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.draft.default_variant_preference import DefaultVariantPreference
from acme_data.domains.experimentation.variant.draft.variant_digest import variant_digest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingAnalysisNoticeStatus(StrEnum):
    """Where a pending analysis notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingAnalysisNotice:
    """The record of a pending analysis notice and its current status."""

    code: str
    title: str
    name: str
    minimum: float
    source: str
    status: PendingAnalysisNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisNoticeStatus) -> bool:
        match self.status:
            case PendingAnalysisNoticeStatus.IDLE:
                match next_:
                    case PendingAnalysisNoticeStatus.STOPPED:
                        return True
                return False
            case PendingAnalysisNoticeStatus.WARMING:
                return next_ == PendingAnalysisNoticeStatus.DRAINING or next_ == PendingAnalysisNoticeStatus.STOPPED
            case PendingAnalysisNoticeStatus.READY:
                match next_:
                    case PendingAnalysisNoticeStatus.STOPPED:
                        return True
                return False
            case PendingAnalysisNoticeStatus.DRAINING:
                return next_ == PendingAnalysisNoticeStatus.STOPPED
        return False

    def move_to(self, next_: PendingAnalysisNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending analysis notice'} {self.code}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> PendingAnalysisNotice:
        return PendingAnalysisNotice(
            code=self.code,
            title=self.title,
            name=self.name,
            minimum=self.minimum,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_analysis_notice(code: str, title: str) -> PendingAnalysisNotice:
    """Starts a pending analysis notice in status idle."""
    return PendingAnalysisNotice(
        code=code,
        title=title,
        name="",
        minimum=0.0,
        source="",
        status=PendingAnalysisNoticeStatus.IDLE,
    )


class PendingAnalysisNoticeRule(Protocol):
    """A rule a pending analysis notice must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisNotice) -> list[str]: ...


@dataclass
class PendingAnalysisNoticeCodeLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisNoticeRequiredNameRule:
    message: str

    def check(self, item: PendingAnalysisNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisNoticeNameLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisNoticeTitleLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisNoticeValidator:
    """Runs every rule of a pending analysis notice."""

    rules: list[PendingAnalysisNoticeRule]

    def validate(self, item: PendingAnalysisNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAnalysisNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_notice_validator() -> PendingAnalysisNoticeValidator:
    return PendingAnalysisNoticeValidator(
        rules=[PendingAnalysisNoticeCodeLengthRule(max_length=120), PendingAnalysisNoticeRequiredNameRule(message="pending analysis notice needs an entry"), PendingAnalysisNoticeNameLengthRule(max_length=16), PendingAnalysisNoticeTitleLengthRule(max_length=255)],
    )


class PendingAnalysisNoticeStore(Protocol):
    """Keeps pending analysis notices by code."""

    def find(self, code: str) -> PendingAnalysisNotice | None: ...

    def save(self, item: PendingAnalysisNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAnalysisNotice]: ...


@dataclass
class MemoryPendingAnalysisNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAnalysisNotice]
    order: list[str]

    def find(self, code: str) -> PendingAnalysisNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAnalysisNotice) -> None:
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

    def list(self) -> list[PendingAnalysisNotice]:
        out: list[PendingAnalysisNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_analysis_notice_store() -> PendingAnalysisNoticeStore:
    return MemoryPendingAnalysisNoticeStore(items={}, order=[])


@dataclass
class CachedPendingAnalysisNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAnalysisNoticeStore
    entries: dict[str, PendingAnalysisNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAnalysisNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAnalysisNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAnalysisNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAnalysisNotice]:
        return self.inner.list()


def new_cached_pending_analysis_notice_store(
    inner: MemoryPendingAnalysisNoticeStore,
    ttl: int,
    clock: Clock,
) -> PendingAnalysisNoticeStore:
    return CachedPendingAnalysisNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAnalysisNoticeQuery:
    """Selects pending analysis notices. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAnalysisNotice) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAnalysisNotice]) -> list[PendingAnalysisNotice]:
        matched: list[PendingAnalysisNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_analysis_notices(
    store: PendingAnalysisNoticeStore,
    query: PendingAnalysisNoticeQuery,
) -> list[PendingAnalysisNotice]:
    return query.apply(store.list())


class PendingAnalysisNoticeStep(Protocol):
    """One step of the pending analysis notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float: ...


@dataclass
class PendingAnalysisNoticeMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumPendingAnalysisNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingAnalysisNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingAnalysisNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourcePendingAnalysisNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PendingAnalysisNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingAnalysisNoticeEngine:
    """Runs the pending analysis notice steps in order and keeps a trace of each."""

    steps: list[PendingAnalysisNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingAnalysisNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingAnalysisNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_analysis_notice_engine() -> PendingAnalysisNoticeEngine:
    return PendingAnalysisNoticeEngine(
        steps=[PendingAnalysisNoticeMinimumOffsetAdjuster(weight=1.8), MinimumPendingAnalysisNoticeAdjuster(minimum=24.7), TieredPendingAnalysisNoticeAdjuster(bounds=[4226.0, 6069.0], rates=[0.93, 1.11]), RoundingPendingAnalysisNoticeAdjuster(step=0.5), SourcePendingAnalysisNoticeAdjuster(factors={"online": 1.37, "east": 1.05, "west": 0.86})],
        trace=[],
        floor=3.9,
        ceiling=73884.4,
    )


@dataclass
class PendingAnalysisNoticeView:
    """How screens and exports show a pending analysis notice."""

    code: str
    title: str
    name_text: str
    minimum: str
    source: str
    status_label: str


def to_pending_analysis_notice_view(item: PendingAnalysisNotice) -> PendingAnalysisNoticeView:
    return PendingAnalysisNoticeView(
        code=item.code,
        title=item.title,
        name_text=truncate(item.name, 64),
        minimum=format(item.minimum, ".2f"),
        source=truncate(item.source, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_analysis_notice_views(items: list[PendingAnalysisNotice]) -> list[PendingAnalysisNoticeView]:
    views: list[PendingAnalysisNoticeView] = []
    for item in items:
        views.append(to_pending_analysis_notice_view(item))
    return views


def sum_pending_analysis_notice_view(view: PendingAnalysisNoticeView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


def merge_pending_analysis_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_analysis_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-analysis-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_analysis_notice_code(code: str) -> str:
    """Puts a pending analysis notice code in its canonical PAN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAN-"):
        return clean
    return f"PAN-{clean.replace(' ', '-')}"


def classify_pending_analysis_notice(score: float) -> str:
    """Names the band a pending analysis notice score falls in."""
    if score < 49.1:
        return "low"
    if score < 66.7:
        return "watch"
    if score < 97.0:
        return "high"
    return "minimal"


def summarize_default_variant_preferences_for_notice(items: list[DefaultVariantPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_pending_analysis_notices_from_preference(
    items: list[DefaultVariantPreference],
) -> list[PendingAnalysisNotice]:
    out: list[PendingAnalysisNotice] = []
    for item in items:
        derived = new_pending_analysis_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_pending_analysis_notice_extra(item: PendingAnalysisNotice) -> float:
    return variant_digest_weight(5, True)
