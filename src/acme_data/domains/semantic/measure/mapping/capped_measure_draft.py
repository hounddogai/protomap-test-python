"""Capped measure drafts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CappedMeasureDraftStatus(StrEnum):
    """Where a capped measure draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedMeasureDraft:
    """A capped measure draft as the measure team keeps it."""

    code: str
    title: str
    source: str
    maximum: float
    notes: str
    region: str
    approved: bool
    margin: float
    ceiling: float
    tags: list[str]
    status: CappedMeasureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMeasureDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedMeasureDraftStatus) -> bool:
        match self.status:
            case CappedMeasureDraftStatus.IDLE:
                return next_ == CappedMeasureDraftStatus.WARMING or next_ == CappedMeasureDraftStatus.STOPPED
            case CappedMeasureDraftStatus.WARMING:
                match next_:
                    case CappedMeasureDraftStatus.DRAINING:
                        return True
                return False
            case CappedMeasureDraftStatus.READY:
                return next_ == CappedMeasureDraftStatus.DRAINING
            case CappedMeasureDraftStatus.DRAINING:
                return next_ == CappedMeasureDraftStatus.STOPPED
        return False

    def move_to(self, next_: CappedMeasureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped measure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.ceiling - self.margin, 2)

    def copy(self) -> CappedMeasureDraft:
        return CappedMeasureDraft(
            code=self.code,
            title=self.title,
            source=self.source,
            maximum=self.maximum,
            notes=self.notes,
            region=self.region,
            approved=self.approved,
            margin=self.margin,
            ceiling=self.ceiling,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_measure_draft(code: str, title: str) -> CappedMeasureDraft:
    """Starts a capped measure draft in status idle."""
    return CappedMeasureDraft(
        code=code,
        title=title,
        source="",
        maximum=0.0,
        notes="",
        region="",
        approved=False,
        margin=0.0,
        ceiling=0.0,
        tags=[],
        status=CappedMeasureDraftStatus.IDLE,
    )


class CappedMeasureDraftRule(Protocol):
    """A rule a capped measure draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedMeasureDraft) -> list[str]: ...


@dataclass
class CappedMeasureDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedMeasureDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class CappedMeasureDraftRequiredTitleRule:
    message: str

    def check(self, item: CappedMeasureDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMeasureDraftSourceLengthRule:
    max_length: int

    def check(self, item: CappedMeasureDraft) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMeasureDraftCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedMeasureDraft) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedMeasureDraftRequiredSourceRule:
    message: str

    def check(self, item: CappedMeasureDraft) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMeasureDraftRequiredNotesRule:
    message: str

    def check(self, item: CappedMeasureDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMeasureDraftValidator:
    """Runs every rule of a capped measure draft."""

    rules: list[CappedMeasureDraftRule]

    def validate(self, item: CappedMeasureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMeasureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMeasureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_measure_draft_validator() -> CappedMeasureDraftValidator:
    return CappedMeasureDraftValidator(
        rules=[CappedMeasureDraftAllowedTitleRule(allowed=["strict"]), CappedMeasureDraftRequiredTitleRule(message="capped measure draft needs a value"), CappedMeasureDraftSourceLengthRule(max_length=255), CappedMeasureDraftCeilingRangeRule(min=6.8, max=490.5), CappedMeasureDraftRequiredSourceRule(message="capped measure draft needs a value"), CappedMeasureDraftRequiredNotesRule(message="capped measure draft needs this field")],
    )


class CappedMeasureDraftStore(Protocol):
    """Keeps capped measure drafts by code."""

    def find(self, code: str) -> CappedMeasureDraft | None: ...

    def save(self, item: CappedMeasureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMeasureDraft]: ...


@dataclass
class MemoryCappedMeasureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMeasureDraft]
    order: list[str]

    def find(self, code: str) -> CappedMeasureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMeasureDraft) -> None:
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

    def list(self) -> list[CappedMeasureDraft]:
        out: list[CappedMeasureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_measure_draft_store() -> CappedMeasureDraftStore:
    return MemoryCappedMeasureDraftStore(items={}, order=[])


@dataclass
class CachedCappedMeasureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMeasureDraftStore
    entries: dict[str, CappedMeasureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMeasureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMeasureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMeasureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMeasureDraft]:
        return self.inner.list()


def new_cached_capped_measure_draft_store(
    inner: MemoryCappedMeasureDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedMeasureDraftStore:
    return CachedCappedMeasureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMeasureDraftQuery:
    """Selects capped measure drafts. Empty fields match all."""

    source: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMeasureDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMeasureDraft]) -> list[CappedMeasureDraft]:
        matched: list[CappedMeasureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_measure_drafts(
    store: CappedMeasureDraftStore,
    query: CappedMeasureDraftQuery,
) -> list[CappedMeasureDraft]:
    return query.apply(store.list())


class CappedMeasureDraftAdjuster(Protocol):
    """One step of the capped measure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMeasureDraft, value: float) -> float: ...


@dataclass
class MinimumCappedMeasureDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedMeasureDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedMeasureDraftCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class SourceCappedMeasureDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedMeasureDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedMeasureDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedMeasureDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedMeasureDraftEngine:
    """Runs the capped measure draft steps in order and keeps a trace of each."""

    steps: list[CappedMeasureDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedMeasureDraft) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CappedMeasureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_measure_draft_engine(flags: Registry) -> CappedMeasureDraftEngine:
    return CappedMeasureDraftEngine(
        steps=[MinimumCappedMeasureDraftAdjuster(minimum=17.0), TieredCappedMeasureDraftAdjuster(bounds=[2397.0, 2644.0, 3358.0, 7934.0], rates=[1.16, 1.14, 0.98, 0.85]), CappedMeasureDraftCeilingOffsetAdjuster(weight=1.15), SourceCappedMeasureDraftAdjuster(factors={"central": 1.36, "north": 1.24, "retail": 1.07}), RoundingCappedMeasureDraftAdjuster(step=1.0), FlaggedCappedMeasureDraftAdjuster(flags=flags, flag="capped-measure-draft-regional", percent=4.4)],
        trace=[],
        floor=1.2,
        ceiling=8484.0,
    )


@dataclass
class CappedMeasureDraftView:
    """How screens and exports show a capped measure draft."""

    code: str
    title: str
    source: str
    maximum: str
    notes_text: str
    region_text: str
    approved_text: str
    margin_text: str
    ceiling: str
    status_label: str


def to_capped_measure_draft_view(item: CappedMeasureDraft) -> CappedMeasureDraftView:
    return CappedMeasureDraftView(
        code=truncate(item.code, 64),
        title=item.title,
        source=truncate(item.source, 40),
        maximum=format(item.maximum, ".2f"),
        notes_text=item.notes,
        region_text=item.region,
        approved_text=f"{item.approved}",
        margin_text=format(item.margin, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_measure_draft_views(items: list[CappedMeasureDraft]) -> list[CappedMeasureDraftView]:
    views: list[CappedMeasureDraftView] = []
    for item in items:
        views.append(to_capped_measure_draft_view(item))
    return views


def sum_capped_measure_draft_view(view: CappedMeasureDraftView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_margin = float(view.margin_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_maximum + parsed_margin + parsed_ceiling


@dataclass
class CappedMeasureDraftWorkflow:
    """Moves capped measure drafts through their life cycle and keeps a journal of what it did."""

    store: CappedMeasureDraftStore
    validator: CappedMeasureDraftValidator
    clock: Clock
    journal: list[str]
    engine: CappedMeasureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMeasureDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMeasureDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_measure_draft_workflow(
    store: CappedMeasureDraftStore,
    clock: Clock,
    flags: Registry,
) -> CappedMeasureDraftWorkflow:
    return CappedMeasureDraftWorkflow(
        store=store,
        validator=default_capped_measure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_measure_draft_engine(flags),
    )


def merge_capped_measure_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_measure_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_measure_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
