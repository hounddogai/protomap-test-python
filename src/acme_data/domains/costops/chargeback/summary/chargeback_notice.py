"""Chargeback notices: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.tier.chargeback_audit import (
    ChargebackAudit,
    normalize_chargeback_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ChargebackNoticeStatus(StrEnum):
    """Where a chargeback notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackNotice:
    """One chargeback notice, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    feature_name: str
    ceiling: float
    active: bool
    margin: float
    attempts: int
    checksum: str
    maximum: float
    reviewer: str
    status: ChargebackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackNoticeStatus) -> bool:
        match self.status:
            case ChargebackNoticeStatus.PLANNED:
                match next_:
                    case ChargebackNoticeStatus.IN_PROGRESS | ChargebackNoticeStatus.COMPLETED:
                        return True
                return False
            case ChargebackNoticeStatus.SCHEDULED:
                return next_ == ChargebackNoticeStatus.COMPLETED
            case ChargebackNoticeStatus.IN_PROGRESS:
                return next_ == ChargebackNoticeStatus.CANCELLED
            case ChargebackNoticeStatus.COMPLETED:
                match next_:
                    case ChargebackNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(self.ceiling - float(self.attempts), 2)

    def copy(self) -> ChargebackNotice:
        return ChargebackNotice(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            feature_name=self.feature_name,
            ceiling=self.ceiling,
            active=self.active,
            margin=self.margin,
            attempts=self.attempts,
            checksum=self.checksum,
            maximum=self.maximum,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_chargeback_notice(code: str, title: str) -> ChargebackNotice:
    """Starts a chargeback notice in status planned."""
    return ChargebackNotice(
        code=code,
        title=title,
        watermark=0,
        feature_name="",
        ceiling=0.0,
        active=False,
        margin=0.0,
        attempts=0,
        checksum="",
        maximum=0.0,
        reviewer="",
        status=ChargebackNoticeStatus.PLANNED,
    )


class ChargebackNoticeStore(Protocol):
    """Keeps chargeback notices by code."""

    def find(self, code: str) -> ChargebackNotice | None: ...

    def save(self, item: ChargebackNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackNotice]: ...


@dataclass
class MemoryChargebackNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackNotice]
    order: list[str]

    def find(self, code: str) -> ChargebackNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackNotice) -> None:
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

    def list(self) -> list[ChargebackNotice]:
        out: list[ChargebackNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_notice_store() -> ChargebackNoticeStore:
    return MemoryChargebackNoticeStore(items={}, order=[])


@dataclass
class CachedChargebackNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackNoticeStore
    entries: dict[str, ChargebackNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackNotice]:
        return self.inner.list()


def new_cached_chargeback_notice_store(
    inner: MemoryChargebackNoticeStore,
    ttl: int,
    clock: Clock,
) -> ChargebackNoticeStore:
    return CachedChargebackNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackNoticeQuery:
    """Selects chargeback notices. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackNotice]) -> list[ChargebackNotice]:
        matched: list[ChargebackNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_notices(store: ChargebackNoticeStore, query: ChargebackNoticeQuery) -> list[ChargebackNotice]:
    return query.apply(store.list())


class ChargebackNoticeStep(Protocol):
    """One step of the chargeback notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackNotice, value: float) -> float: ...


@dataclass
class PercentChargebackNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingChargebackNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChargebackNoticeCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ChargebackNotice, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitleChargebackNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ChargebackNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedChargebackNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackNoticeEngine:
    """Runs the chargeback notice steps in order and keeps a trace of each."""

    steps: list[ChargebackNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackNotice) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_notice_engine(flags: Registry) -> ChargebackNoticeEngine:
    return ChargebackNoticeEngine(
        steps=[PercentChargebackNoticeAdjuster(percent=2.1), RoundingChargebackNoticeAdjuster(step=0.05), ChargebackNoticeCeilingOffsetAdjuster(weight=0.8), TitleChargebackNoticeAdjuster(factors={"south": 1.34}), FlaggedChargebackNoticeAdjuster(flags=flags, flag="chargeback-notice-capped", percent=1.2)],
        trace=[],
        floor=1.0,
        ceiling=96370.8,
    )


@dataclass
class ChargebackNoticeView:
    """How screens and exports show a chargeback notice."""

    code: str
    title: str
    watermark_text: str
    feature_name_text: str
    ceiling: str
    active_text: str
    margin: str
    attempts: str
    checksum: str
    maximum: str
    reviewer_text: str
    status_label: str


def to_chargeback_notice_view(item: ChargebackNotice) -> ChargebackNoticeView:
    return ChargebackNoticeView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        watermark_text=str(item.watermark),
        feature_name_text=truncate(item.feature_name, 120),
        ceiling=format(item.ceiling, ".2f"),
        active_text=f"{item.active}",
        margin=format(item.margin, ".2f"),
        attempts=str(item.attempts),
        checksum=item.checksum,
        maximum=format(item.maximum, ".2f"),
        reviewer_text=truncate(item.reviewer, 80),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_notice_views(items: list[ChargebackNotice]) -> list[ChargebackNoticeView]:
    views: list[ChargebackNoticeView] = []
    for item in items:
        views.append(to_chargeback_notice_view(item))
    return views


def sum_chargeback_notice_view(view: ChargebackNoticeView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_ceiling = float(view.ceiling)
    parsed_margin = float(view.margin)
    return float(parsed_watermark) + parsed_ceiling + parsed_margin


def chargeback_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_chargeback_notice_code(code: str) -> str:
    """Puts a chargeback notice code in its canonical CN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CN-"):
        return clean
    return f"CN-{clean.replace(' ', '-')}"


def classify_chargeback_notice(score: float) -> str:
    """Names the band a chargeback notice score falls in."""
    if score < 43.3:
        return "minimal"
    if score < 51.6:
        return "critical"
    return "medium"


def summarize_chargeback_audits_for_notice(items: list[ChargebackAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_chargeback_notices_from_audit(items: list[ChargebackAudit]) -> list[ChargebackNotice]:
    out: list[ChargebackNotice] = []
    for item in items:
        derived = new_chargeback_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_chargeback_notice(item: ChargebackNotice) -> str:
    return normalize_chargeback_audit_code(item.code)
