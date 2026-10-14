"""Glossary term reservations: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.proposal.fallback_certification_segment import (
    FallbackCertificationSegment,
    fallback_certification_segment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlossaryTermReservationStatus(StrEnum):
    """Where a glossary term reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermReservation:
    """The record of a glossary term reservation and its current status."""

    code: str
    title: str
    watermark: int
    tags: list[str]
    quantity: int
    feature_name: str
    notes: str
    null_ratio: float
    status: GlossaryTermReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermReservationStatus) -> bool:
        match self.status:
            case GlossaryTermReservationStatus.REQUESTED:
                match next_:
                    case GlossaryTermReservationStatus.GRANTED | GlossaryTermReservationStatus.EXPIRED:
                        return True
                return False
            case GlossaryTermReservationStatus.GRANTED:
                return next_ == GlossaryTermReservationStatus.REVOKED or next_ == GlossaryTermReservationStatus.EXPIRED
            case GlossaryTermReservationStatus.REVOKED:
                match next_:
                    case GlossaryTermReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term reservation'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.null_ratio * float(self.quantity), 2)

    def copy(self) -> GlossaryTermReservation:
        return GlossaryTermReservation(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            tags=self.tags,
            quantity=self.quantity,
            feature_name=self.feature_name,
            notes=self.notes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_reservation(code: str, title: str) -> GlossaryTermReservation:
    """Starts a glossary term reservation in status requested."""
    return GlossaryTermReservation(
        code=code,
        title=title,
        watermark=0,
        tags=[],
        quantity=0,
        feature_name="",
        notes="",
        null_ratio=0.0,
        status=GlossaryTermReservationStatus.REQUESTED,
    )


class GlossaryTermReservationRule(Protocol):
    """A rule a glossary term reservation must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermReservation) -> list[str]: ...


@dataclass
class GlossaryTermReservationRequiredNotesRule:
    message: str

    def check(self, item: GlossaryTermReservation) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermReservationCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermReservationAllowedNotesRule:
    allowed: list[str]

    def check(self, item: GlossaryTermReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is below minimum"]
        return []


@dataclass
class GlossaryTermReservationFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermReservation) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermReservationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermReservation) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermReservationValidator:
    """Runs every rule of a glossary term reservation."""

    rules: list[GlossaryTermReservationRule]

    def validate(self, item: GlossaryTermReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_reservation_validator() -> GlossaryTermReservationValidator:
    return GlossaryTermReservationValidator(
        rules=[GlossaryTermReservationRequiredNotesRule(message="glossary term reservation needs a value"), GlossaryTermReservationCodeLengthRule(max_length=64), GlossaryTermReservationAllowedNotesRule(allowed=[]), GlossaryTermReservationFeatureNameLengthRule(max_length=64), GlossaryTermReservationWatermarkRangeRule(min=255, max=3600)],
    )


class GlossaryTermReservationStore(Protocol):
    """Keeps glossary term reservations by code."""

    def find(self, code: str) -> GlossaryTermReservation | None: ...

    def save(self, item: GlossaryTermReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermReservation]: ...


@dataclass
class MemoryGlossaryTermReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermReservation]
    order: list[str]

    def find(self, code: str) -> GlossaryTermReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermReservation) -> None:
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

    def list(self) -> list[GlossaryTermReservation]:
        out: list[GlossaryTermReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_reservation_store() -> GlossaryTermReservationStore:
    return MemoryGlossaryTermReservationStore(items={}, order=[])


@dataclass
class CachedGlossaryTermReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermReservationStore
    entries: dict[str, GlossaryTermReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermReservation]:
        return self.inner.list()


def new_cached_glossary_term_reservation_store(
    inner: MemoryGlossaryTermReservationStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermReservationStore:
    return CachedGlossaryTermReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermReservationQuery:
    """Selects glossary term reservations. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermReservation]) -> list[GlossaryTermReservation]:
        matched: list[GlossaryTermReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_reservations(
    store: GlossaryTermReservationStore,
    query: GlossaryTermReservationQuery,
) -> list[GlossaryTermReservation]:
    return query.apply(store.list())


class GlossaryTermReservationStep(Protocol):
    """One step of the glossary term reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermReservation, value: float) -> float: ...


@dataclass
class MinimumGlossaryTermReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlossaryTermReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlossaryTermReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlossaryTermReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermReservationEngine:
    """Runs the glossary term reservation steps in order and keeps a trace of each."""

    steps: list[GlossaryTermReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermReservation) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_reservation_engine(flags: Registry) -> GlossaryTermReservationEngine:
    return GlossaryTermReservationEngine(
        steps=[MinimumGlossaryTermReservationAdjuster(minimum=18.3), FlaggedGlossaryTermReservationAdjuster(flags=flags, flag="glossary-term-reservation-capped", percent=7.4), TitleGlossaryTermReservationAdjuster(factors={"east": 1.0})],
        trace=[],
        floor=3.0,
        ceiling=41704.4,
    )


@dataclass
class GlossaryTermReservationView:
    """How screens and exports show a glossary term reservation."""

    code_text: str
    title: str
    watermark_text: str
    quantity_text: str
    feature_name: str
    notes: str
    null_ratio: str
    status_label: str


def to_glossary_term_reservation_view(item: GlossaryTermReservation) -> GlossaryTermReservationView:
    return GlossaryTermReservationView(
        code_text=item.code,
        title=truncate(item.title, 40),
        watermark_text=str(item.watermark),
        quantity_text=str(item.quantity),
        feature_name=truncate(item.feature_name, 64),
        notes=item.notes,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_reservation_views(items: list[GlossaryTermReservation]) -> list[GlossaryTermReservationView]:
    views: list[GlossaryTermReservationView] = []
    for item in items:
        views.append(to_glossary_term_reservation_view(item))
    return views


def sum_glossary_term_reservation_view(view: GlossaryTermReservationView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_quantity = int(view.quantity_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_watermark) + float(parsed_quantity) + parsed_null_ratio


def glossary_term_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_glossary_term_reservation_code(code: str) -> str:
    """Puts a glossary term reservation code in its canonical GTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTR-"):
        return clean
    return f"GTR-{clean.replace(' ', '-')}"


def classify_glossary_term_reservation(score: float) -> str:
    """Names the band a glossary term reservation score falls in."""
    if score < 40.3:
        return "watch"
    if score < 42.1:
        return "ok"
    if score < 95.2:
        return "elevated"
    return "minimal"


def glossary_term_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_fallback_certification_segments_for_reservation(
    items: list[FallbackCertificationSegment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_glossary_term_reservations_from_segment(
    items: list[FallbackCertificationSegment],
) -> list[GlossaryTermReservation]:
    out: list[GlossaryTermReservation] = []
    for item in items:
        derived = new_glossary_term_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_glossary_term_reservation(item: GlossaryTermReservation) -> str:
    return fallback_certification_segment_bucket(item.adjusted_volume())
