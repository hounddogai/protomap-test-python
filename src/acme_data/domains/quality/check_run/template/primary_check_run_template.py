"""Primary check run templates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class PrimaryCheckRunTemplateStatus(StrEnum):
    """Where a primary check run template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCheckRunTemplate:
    """One primary check run template, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    title: str
    row_count: int
    created_at: int
    status: PrimaryCheckRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCheckRunTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCheckRunTemplateStatus) -> bool:
        match self.status:
            case PrimaryCheckRunTemplateStatus.OPEN:
                return next_ == PrimaryCheckRunTemplateStatus.RESOLVED
            case PrimaryCheckRunTemplateStatus.IN_REVIEW:
                match next_:
                    case PrimaryCheckRunTemplateStatus.RESOLVED | PrimaryCheckRunTemplateStatus.ARCHIVED:
                        return True
                return False
            case PrimaryCheckRunTemplateStatus.RESOLVED:
                return next_ == PrimaryCheckRunTemplateStatus.REOPENED or next_ == PrimaryCheckRunTemplateStatus.ARCHIVED
            case PrimaryCheckRunTemplateStatus.REOPENED:
                match next_:
                    case PrimaryCheckRunTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCheckRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary check run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.created_at) * float(self.row_count), 2)

    def copy(self) -> PrimaryCheckRunTemplate:
        return PrimaryCheckRunTemplate(
            code=self.code,
            name=self.name,
            channel=self.channel,
            title=self.title,
            row_count=self.row_count,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_check_run_template(code: str, name: str) -> PrimaryCheckRunTemplate:
    """Starts a primary check run template in status open."""
    return PrimaryCheckRunTemplate(
        code=code,
        name=name,
        channel="",
        title="",
        row_count=0,
        created_at=0,
        status=PrimaryCheckRunTemplateStatus.OPEN,
    )


class PrimaryCheckRunTemplateRule(Protocol):
    """A rule a primary check run template must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]: ...


@dataclass
class PrimaryCheckRunTemplateNameLengthRule:
    max_length: int

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCheckRunTemplateRequiredTitleRule:
    message: str

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunTemplateAllowedChannelRule:
    allowed: list[str]

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is out of range"]
        return []


@dataclass
class PrimaryCheckRunTemplateRequiredNameRule:
    message: str

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunTemplateTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCheckRunTemplateRequiredChannelRule:
    message: str

    def check(self, item: PrimaryCheckRunTemplate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunTemplateValidator:
    """Runs every rule of a primary check run template."""

    rules: list[PrimaryCheckRunTemplateRule]

    def validate(self, item: PrimaryCheckRunTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCheckRunTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCheckRunTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_check_run_template_validator() -> PrimaryCheckRunTemplateValidator:
    return PrimaryCheckRunTemplateValidator(
        rules=[PrimaryCheckRunTemplateNameLengthRule(max_length=64), PrimaryCheckRunTemplateRequiredTitleRule(message="primary check run template needs this field"), PrimaryCheckRunTemplateAllowedChannelRule(allowed=["pending", "strict", "regional"]), PrimaryCheckRunTemplateRequiredNameRule(message="primary check run template needs an entry"), PrimaryCheckRunTemplateTitleLengthRule(max_length=3600), PrimaryCheckRunTemplateRequiredChannelRule(message="primary check run template needs an entry")],
    )


class PrimaryCheckRunTemplateStore(Protocol):
    """Keeps primary check run templates by code."""

    def find(self, code: str) -> PrimaryCheckRunTemplate | None: ...

    def save(self, item: PrimaryCheckRunTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCheckRunTemplate]: ...


@dataclass
class MemoryPrimaryCheckRunTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCheckRunTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryCheckRunTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCheckRunTemplate) -> None:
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

    def list(self) -> list[PrimaryCheckRunTemplate]:
        out: list[PrimaryCheckRunTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_check_run_template_store() -> PrimaryCheckRunTemplateStore:
    return MemoryPrimaryCheckRunTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryCheckRunTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCheckRunTemplateStore
    entries: dict[str, PrimaryCheckRunTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCheckRunTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCheckRunTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCheckRunTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCheckRunTemplate]:
        return self.inner.list()


def new_cached_primary_check_run_template_store(
    inner: MemoryPrimaryCheckRunTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCheckRunTemplateStore:
    return CachedPrimaryCheckRunTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCheckRunTemplateQuery:
    """Selects primary check run templates. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCheckRunTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCheckRunTemplate]) -> list[PrimaryCheckRunTemplate]:
        matched: list[PrimaryCheckRunTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_check_run_templates(
    store: PrimaryCheckRunTemplateStore,
    query: PrimaryCheckRunTemplateQuery,
) -> list[PrimaryCheckRunTemplate]:
    return query.apply(store.list())


class PrimaryCheckRunTemplateStep(Protocol):
    """One step of the primary check run template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCheckRunTemplate, value: float) -> float: ...


@dataclass
class TieredPrimaryCheckRunTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCheckRunTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryCheckRunTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCheckRunTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryCheckRunTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCheckRunTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryCheckRunTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCheckRunTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCheckRunTemplateEngine:
    """Runs the primary check run template steps in order and keeps a trace of each."""

    steps: list[PrimaryCheckRunTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryCheckRunTemplate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[PrimaryCheckRunTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_check_run_template_engine() -> PrimaryCheckRunTemplateEngine:
    return PrimaryCheckRunTemplateEngine(
        steps=[TieredPrimaryCheckRunTemplateAdjuster(bounds=[761.0, 3399.0, 9152.0], rates=[0.93, 0.87, 0.91]), PercentPrimaryCheckRunTemplateAdjuster(percent=-21.7), MinimumPrimaryCheckRunTemplateAdjuster(minimum=14.8), CapPrimaryCheckRunTemplateAdjuster(cap=5418.0)],
        trace=[],
        floor=4.2,
        ceiling=70371.1,
    )


def normalize_primary_check_run_template_code(code: str) -> str:
    """Puts a primary check run template code in its canonical PCRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCRT-"):
        return clean
    return f"PCRT-{clean.replace(' ', '-')}"


def classify_primary_check_run_template(score: float) -> str:
    """Names the band a primary check run template score falls in."""
    if score < 20.6:
        return "medium"
    if score < 59.9:
        return "ok"
    if score < 75.4:
        return "critical"
    if score < 82.3:
        return "minimal"
    return "elevated"


def primary_check_run_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
