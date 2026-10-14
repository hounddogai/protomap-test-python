"""Purpose templates: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.digest.consent_rule import ConsentRule, normalize_consent_rule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PurposeTemplateStatus(StrEnum):
    """Where a purpose template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PurposeTemplate:
    """One purpose template, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    priority: int
    ratio: float
    unit: str
    reviewer: str
    country: str
    drift: float
    status: PurposeTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PurposeTemplateStatus) -> bool:
        match self.status:
            case PurposeTemplateStatus.NEW:
                return next_ == PurposeTemplateStatus.FAILED
            case PurposeTemplateStatus.QUEUED:
                return next_ == PurposeTemplateStatus.RUNNING or next_ == PurposeTemplateStatus.DONE
            case PurposeTemplateStatus.RUNNING:
                match next_:
                    case PurposeTemplateStatus.DONE | PurposeTemplateStatus.FAILED:
                        return True
                return False
            case PurposeTemplateStatus.DONE:
                match next_:
                    case PurposeTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.priority) * self.ratio, 2)

    def copy(self) -> PurposeTemplate:
        return PurposeTemplate(
            code=self.code,
            title=self.title,
            locale=self.locale,
            priority=self.priority,
            ratio=self.ratio,
            unit=self.unit,
            reviewer=self.reviewer,
            country=self.country,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_purpose_template(code: str, title: str) -> PurposeTemplate:
    """Starts a purpose template in status new."""
    return PurposeTemplate(
        code=code,
        title=title,
        locale="",
        priority=0,
        ratio=0.0,
        unit="",
        reviewer="",
        country="",
        drift=0.0,
        status=PurposeTemplateStatus.NEW,
    )


class PurposeTemplateStore(Protocol):
    """Keeps purpose templates by code."""

    def find(self, code: str) -> PurposeTemplate | None: ...

    def save(self, item: PurposeTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeTemplate]: ...


@dataclass
class MemoryPurposeTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeTemplate]
    order: list[str]

    def find(self, code: str) -> PurposeTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeTemplate) -> None:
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

    def list(self) -> list[PurposeTemplate]:
        out: list[PurposeTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_template_store() -> PurposeTemplateStore:
    return MemoryPurposeTemplateStore(items={}, order=[])


@dataclass
class CachedPurposeTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeTemplateStore
    entries: dict[str, PurposeTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeTemplate]:
        return self.inner.list()


def new_cached_purpose_template_store(
    inner: MemoryPurposeTemplateStore,
    ttl: int,
    clock: Clock,
) -> PurposeTemplateStore:
    return CachedPurposeTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeTemplateQuery:
    """Selects purpose templates. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeTemplate]) -> list[PurposeTemplate]:
        matched: list[PurposeTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_templates(store: PurposeTemplateStore, query: PurposeTemplateQuery) -> list[PurposeTemplate]:
    return query.apply(store.list())


class PurposeTemplateFactor(Protocol):
    """One step of the purpose template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeTemplate, value: float) -> float: ...


@dataclass
class MinimumPurposeTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPurposeTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocalePurposeTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PurposeTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeTemplateRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: PurposeTemplate, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PurposeTemplateEngine:
    """Runs the purpose template steps in order and keeps a trace of each."""

    steps: list[PurposeTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeTemplate) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_template_engine() -> PurposeTemplateEngine:
    return PurposeTemplateEngine(
        steps=[MinimumPurposeTemplateAdjuster(minimum=4.2), TieredPurposeTemplateAdjuster(bounds=[448.0, 5684.0], rates=[1.12, 1.1]), LocalePurposeTemplateAdjuster(factors={"retail": 0.86}), PurposeTemplateRatioOffsetAdjuster(weight=1.63)],
        trace=[],
        floor=3.2,
        ceiling=67334.4,
    )


@dataclass
class PurposeTemplateView:
    """How screens and exports show a purpose template."""

    code: str
    title: str
    locale: str
    priority: str
    ratio: str
    unit_text: str
    reviewer_text: str
    country_text: str
    drift: str
    status_label: str


def to_purpose_template_view(item: PurposeTemplate) -> PurposeTemplateView:
    return PurposeTemplateView(
        code=truncate(item.code, 64),
        title=item.title,
        locale=truncate(item.locale, 40),
        priority=str(item.priority),
        ratio=format(item.ratio, ".2f"),
        unit_text=item.unit,
        reviewer_text=item.reviewer,
        country_text=item.country,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_template_views(items: list[PurposeTemplate]) -> list[PurposeTemplateView]:
    views: list[PurposeTemplateView] = []
    for item in items:
        views.append(to_purpose_template_view(item))
    return views


def sum_purpose_template_view(view: PurposeTemplateView) -> float:
    parsed_priority = int(view.priority)
    parsed_ratio = float(view.ratio)
    parsed_drift = float(view.drift)
    return float(parsed_priority) + parsed_ratio + parsed_drift


def purpose_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_purpose_template_code(code: str) -> str:
    """Puts a purpose template code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def purpose_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_purpose_template(score: float) -> str:
    """Names the band a purpose template score falls in."""
    if score < 82.1:
        return "high"
    if score < 87.4:
        return "low"
    return "elevated"


def summarize_consent_rules_for_template(items: list[ConsentRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_purpose_templates_from_rule(items: list[ConsentRule]) -> list[PurposeTemplate]:
    out: list[PurposeTemplate] = []
    for item in items:
        derived = new_purpose_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_purpose_template(item: PurposeTemplate) -> str:
    return normalize_consent_rule_code(item.code)
