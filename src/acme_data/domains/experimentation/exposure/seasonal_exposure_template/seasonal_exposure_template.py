"""Seasonal exposure templates: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SeasonalExposureTemplateStatus(StrEnum):
    """Where a seasonal exposure template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalExposureTemplate:
    """A seasonal exposure template as the exposure team keeps it."""

    code: str
    name: str
    score: float
    minimum: float
    threshold: float
    summary: str
    label: str
    contact_email: str
    version: int
    status: SeasonalExposureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureTemplateStatus) -> bool:
        match self.status:
            case SeasonalExposureTemplateStatus.NEW:
                match next_:
                    case SeasonalExposureTemplateStatus.QUEUED | SeasonalExposureTemplateStatus.DONE:
                        return True
                return False
            case SeasonalExposureTemplateStatus.QUEUED:
                return next_ == SeasonalExposureTemplateStatus.DONE
            case SeasonalExposureTemplateStatus.RUNNING:
                return next_ == SeasonalExposureTemplateStatus.DONE
            case SeasonalExposureTemplateStatus.DONE:
                match next_:
                    case SeasonalExposureTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExposureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.threshold + self.minimum, 2)

    def copy(self) -> SeasonalExposureTemplate:
        return SeasonalExposureTemplate(
            code=self.code,
            name=self.name,
            score=self.score,
            minimum=self.minimum,
            threshold=self.threshold,
            summary=self.summary,
            label=self.label,
            contact_email=self.contact_email,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_exposure_template(code: str, name: str) -> SeasonalExposureTemplate:
    """Starts a seasonal exposure template in status new."""
    return SeasonalExposureTemplate(
        code=code,
        name=name,
        score=0.0,
        minimum=0.0,
        threshold=0.0,
        summary="",
        label="",
        contact_email="",
        version=0,
        status=SeasonalExposureTemplateStatus.NEW,
    )


class SeasonalExposureTemplateStore(Protocol):
    """Keeps seasonal exposure templates by code."""

    def find(self, code: str) -> SeasonalExposureTemplate | None: ...

    def save(self, item: SeasonalExposureTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExposureTemplate]: ...


@dataclass
class MemorySeasonalExposureTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExposureTemplate]
    order: list[str]

    def find(self, code: str) -> SeasonalExposureTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExposureTemplate) -> None:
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

    def list(self) -> list[SeasonalExposureTemplate]:
        out: list[SeasonalExposureTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_exposure_template_store() -> SeasonalExposureTemplateStore:
    return MemorySeasonalExposureTemplateStore(items={}, order=[])


@dataclass
class CachedSeasonalExposureTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExposureTemplateStore
    entries: dict[str, SeasonalExposureTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExposureTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExposureTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExposureTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExposureTemplate]:
        return self.inner.list()


def new_cached_seasonal_exposure_template_store(
    inner: MemorySeasonalExposureTemplateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExposureTemplateStore:
    return CachedSeasonalExposureTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExposureTemplateQuery:
    """Selects seasonal exposure templates. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExposureTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExposureTemplate]) -> list[SeasonalExposureTemplate]:
        matched: list[SeasonalExposureTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_exposure_templates(
    store: SeasonalExposureTemplateStore,
    query: SeasonalExposureTemplateQuery,
) -> list[SeasonalExposureTemplate]:
    return query.apply(store.list())


class SeasonalExposureTemplateStep(Protocol):
    """One step of the seasonal exposure template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExposureTemplate, value: float) -> float: ...


@dataclass
class RoundingSeasonalExposureTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExposureTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalExposureTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExposureTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalExposureTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExposureTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExposureTemplateEngine:
    """Runs the seasonal exposure template steps in order and keeps a trace of each."""

    steps: list[SeasonalExposureTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalExposureTemplate) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SeasonalExposureTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_exposure_template_engine(flags: Registry) -> SeasonalExposureTemplateEngine:
    return SeasonalExposureTemplateEngine(
        steps=[RoundingSeasonalExposureTemplateAdjuster(step=0.1), CapSeasonalExposureTemplateAdjuster(cap=40999.0), FlaggedSeasonalExposureTemplateAdjuster(flags=flags, flag="seasonal-exposure-template-weighted", percent=-2.7)],
        trace=[],
        floor=1.0,
        ceiling=43987.1,
    )


@dataclass
class SeasonalExposureTemplateView:
    """How screens and exports show a seasonal exposure template."""

    code_text: str
    name_text: str
    score_text: str
    minimum: str
    threshold_text: str
    summary: str
    label: str
    contact_email: str
    version_text: str
    status_label: str


def to_seasonal_exposure_template_view(item: SeasonalExposureTemplate) -> SeasonalExposureTemplateView:
    return SeasonalExposureTemplateView(
        code_text=item.code,
        name_text=item.name,
        score_text=format(item.score, ".2f"),
        minimum=format(item.minimum, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        summary=item.summary,
        label=item.label,
        contact_email=item.contact_email,
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_exposure_template_views(
    items: list[SeasonalExposureTemplate],
) -> list[SeasonalExposureTemplateView]:
    views: list[SeasonalExposureTemplateView] = []
    for item in items:
        views.append(to_seasonal_exposure_template_view(item))
    return views


def sum_seasonal_exposure_template_view(view: SeasonalExposureTemplateView) -> float:
    parsed_score = float(view.score_text)
    parsed_minimum = float(view.minimum)
    parsed_threshold = float(view.threshold_text)
    return parsed_score + parsed_minimum + parsed_threshold


def seasonal_exposure_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_exposure_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_exposure_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
