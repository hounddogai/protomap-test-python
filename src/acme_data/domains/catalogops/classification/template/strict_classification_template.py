"""Strict classification templates: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StrictClassificationTemplateStatus(StrEnum):
    """Where a strict classification template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictClassificationTemplate:
    """A strict classification template as the classification team keeps it."""

    code: str
    title: str
    amount: float
    threshold: float
    notes: str
    retries: int
    sample_rate: float
    maximum: float
    model_id: str
    status: StrictClassificationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictClassificationTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictClassificationTemplateStatus) -> bool:
        match self.status:
            case StrictClassificationTemplateStatus.NEW:
                match next_:
                    case StrictClassificationTemplateStatus.QUEUED | StrictClassificationTemplateStatus.RUNNING:
                        return True
                return False
            case StrictClassificationTemplateStatus.QUEUED:
                match next_:
                    case StrictClassificationTemplateStatus.RUNNING:
                        return True
                return False
            case StrictClassificationTemplateStatus.RUNNING:
                match next_:
                    case StrictClassificationTemplateStatus.DONE | StrictClassificationTemplateStatus.FAILED:
                        return True
                return False
            case StrictClassificationTemplateStatus.DONE:
                return next_ == StrictClassificationTemplateStatus.FAILED
        return False

    def move_to(self, next_: StrictClassificationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict classification template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict classification template'} {self.code}"

    def effective_value(self) -> float:
        return round(self.amount - self.maximum, 2)

    def copy(self) -> StrictClassificationTemplate:
        return StrictClassificationTemplate(
            code=self.code,
            title=self.title,
            amount=self.amount,
            threshold=self.threshold,
            notes=self.notes,
            retries=self.retries,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_classification_template(code: str, title: str) -> StrictClassificationTemplate:
    """Starts a strict classification template in status new."""
    return StrictClassificationTemplate(
        code=code,
        title=title,
        amount=0.0,
        threshold=0.0,
        notes="",
        retries=0,
        sample_rate=0.0,
        maximum=0.0,
        model_id="",
        status=StrictClassificationTemplateStatus.NEW,
    )


class StrictClassificationTemplateStore(Protocol):
    """Keeps strict classification templates by code."""

    def find(self, code: str) -> StrictClassificationTemplate | None: ...

    def save(self, item: StrictClassificationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictClassificationTemplate]: ...


@dataclass
class MemoryStrictClassificationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictClassificationTemplate]
    order: list[str]

    def find(self, code: str) -> StrictClassificationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictClassificationTemplate) -> None:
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

    def list(self) -> list[StrictClassificationTemplate]:
        out: list[StrictClassificationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_classification_template_store() -> StrictClassificationTemplateStore:
    return MemoryStrictClassificationTemplateStore(items={}, order=[])


@dataclass
class CachedStrictClassificationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictClassificationTemplateStore
    entries: dict[str, StrictClassificationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictClassificationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictClassificationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictClassificationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictClassificationTemplate]:
        return self.inner.list()


def new_cached_strict_classification_template_store(
    inner: MemoryStrictClassificationTemplateStore,
    ttl: int,
    clock: Clock,
) -> StrictClassificationTemplateStore:
    return CachedStrictClassificationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictClassificationTemplateQuery:
    """Selects strict classification templates. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictClassificationTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictClassificationTemplate]) -> list[StrictClassificationTemplate]:
        matched: list[StrictClassificationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_classification_templates(
    store: StrictClassificationTemplateStore,
    query: StrictClassificationTemplateQuery,
) -> list[StrictClassificationTemplate]:
    return query.apply(store.list())


class StrictClassificationTemplateModifier(Protocol):
    """One step of the strict classification template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictClassificationTemplate, value: float) -> float: ...


@dataclass
class FlaggedStrictClassificationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictClassificationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictClassificationTemplateMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: StrictClassificationTemplate, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapStrictClassificationTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictClassificationTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleStrictClassificationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictClassificationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictClassificationTemplateEngine:
    """Runs the strict classification template steps in order and keeps a trace of each."""

    steps: list[StrictClassificationTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictClassificationTemplate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[StrictClassificationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_classification_template_engine(flags: Registry) -> StrictClassificationTemplateEngine:
    return StrictClassificationTemplateEngine(
        steps=[FlaggedStrictClassificationTemplateAdjuster(flags=flags, flag="strict-classification-template-default", percent=7.8), StrictClassificationTemplateMaximumOffsetAdjuster(weight=1.56), CapStrictClassificationTemplateAdjuster(cap=10570.0), TitleStrictClassificationTemplateAdjuster(factors={"retail": 0.74, "south": 0.87})],
        trace=[],
        floor=0.7,
        ceiling=40300.2,
    )


@dataclass
class StrictClassificationTemplateView:
    """How screens and exports show a strict classification template."""

    code: str
    title: str
    amount: str
    threshold: str
    notes: str
    retries: str
    sample_rate: str
    maximum: str
    model_id: str
    status_label: str


def to_strict_classification_template_view(item: StrictClassificationTemplate) -> StrictClassificationTemplateView:
    return StrictClassificationTemplateView(
        code=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        notes=item.notes,
        retries=str(item.retries),
        sample_rate=format(item.sample_rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_strict_classification_template_views(
    items: list[StrictClassificationTemplate],
) -> list[StrictClassificationTemplateView]:
    views: list[StrictClassificationTemplateView] = []
    for item in items:
        views.append(to_strict_classification_template_view(item))
    return views


def sum_strict_classification_template_view(view: StrictClassificationTemplateView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    parsed_retries = int(view.retries)
    return parsed_amount + parsed_threshold + float(parsed_retries)


def normalize_strict_classification_template_code(code: str) -> str:
    """Puts a strict classification template code in its canonical SCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCT-"):
        return clean
    return f"SCT-{clean.replace(' ', '-')}"


def strict_classification_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
