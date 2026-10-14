"""Default cursor templates: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCursorTemplateStatus(StrEnum):
    """Where a default cursor template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultCursorTemplate:
    """One default cursor template, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    active: bool
    currency: str
    phone: str
    ratio: float
    updated_at: int
    revision: int
    freshness_hours: int
    contact_email: str
    status: DefaultCursorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorTemplateStatus) -> bool:
        match self.status:
            case DefaultCursorTemplateStatus.REQUESTED:
                return next_ == DefaultCursorTemplateStatus.GRANTED or next_ == DefaultCursorTemplateStatus.EXPIRED
            case DefaultCursorTemplateStatus.GRANTED:
                return next_ == DefaultCursorTemplateStatus.REVOKED
            case DefaultCursorTemplateStatus.REVOKED:
                return next_ == DefaultCursorTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultCursorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) * self.ratio, 2)

    def copy(self) -> DefaultCursorTemplate:
        return DefaultCursorTemplate(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            active=self.active,
            currency=self.currency,
            phone=self.phone,
            ratio=self.ratio,
            updated_at=self.updated_at,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_cursor_template(code: str, title: str) -> DefaultCursorTemplate:
    """Starts a default cursor template in status requested."""
    return DefaultCursorTemplate(
        code=code,
        title=title,
        capacity=0,
        active=False,
        currency="",
        phone="",
        ratio=0.0,
        updated_at=0,
        revision=0,
        freshness_hours=0,
        contact_email="",
        status=DefaultCursorTemplateStatus.REQUESTED,
    )


class DefaultCursorTemplateRule(Protocol):
    """A rule a default cursor template must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorTemplate) -> list[str]: ...


@dataclass
class DefaultCursorTemplateRequiredCodeRule:
    message: str

    def check(self, item: DefaultCursorTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorTemplateRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultCursorTemplate) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultCursorTemplateTitleLengthRule:
    max_length: int

    def check(self, item: DefaultCursorTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorTemplateValidator:
    """Runs every rule of a default cursor template."""

    rules: list[DefaultCursorTemplateRule]

    def validate(self, item: DefaultCursorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCursorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_template_validator() -> DefaultCursorTemplateValidator:
    return DefaultCursorTemplateValidator(
        rules=[DefaultCursorTemplateRequiredCodeRule(message="default cursor template needs a value"), DefaultCursorTemplateRatioRangeRule(min=1.3, max=3104.8), DefaultCursorTemplateTitleLengthRule(max_length=32)],
    )


class DefaultCursorTemplateStore(Protocol):
    """Keeps default cursor templates by code."""

    def find(self, code: str) -> DefaultCursorTemplate | None: ...

    def save(self, item: DefaultCursorTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorTemplate]: ...


@dataclass
class MemoryDefaultCursorTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorTemplate]
    order: list[str]

    def find(self, code: str) -> DefaultCursorTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorTemplate) -> None:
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

    def list(self) -> list[DefaultCursorTemplate]:
        out: list[DefaultCursorTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_template_store() -> DefaultCursorTemplateStore:
    return MemoryDefaultCursorTemplateStore(items={}, order=[])


@dataclass
class CachedDefaultCursorTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorTemplateStore
    entries: dict[str, DefaultCursorTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorTemplate]:
        return self.inner.list()


def new_cached_default_cursor_template_store(
    inner: MemoryDefaultCursorTemplateStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorTemplateStore:
    return CachedDefaultCursorTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCursorTemplateQuery:
    """Selects default cursor templates. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorTemplate]) -> list[DefaultCursorTemplate]:
        matched: list[DefaultCursorTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_templates(
    store: DefaultCursorTemplateStore,
    query: DefaultCursorTemplateQuery,
) -> list[DefaultCursorTemplate]:
    return query.apply(store.list())


class DefaultCursorTemplateAdjuster(Protocol):
    """One step of the default cursor template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float: ...


@dataclass
class MinimumDefaultCursorTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultCursorTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultCursorTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultCursorTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultCursorTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultCursorTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCursorTemplateEngine:
    """Runs the default cursor template steps in order and keeps a trace of each."""

    steps: list[DefaultCursorTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultCursorTemplate) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCursorTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_cursor_template_engine(flags: Registry) -> DefaultCursorTemplateEngine:
    return DefaultCursorTemplateEngine(
        steps=[MinimumDefaultCursorTemplateAdjuster(minimum=24.2), TieredDefaultCursorTemplateAdjuster(bounds=[2429.0, 3613.0, 8930.0], rates=[0.84, 0.97, 1.15]), PercentDefaultCursorTemplateAdjuster(percent=-0.3), RoundingDefaultCursorTemplateAdjuster(step=1.0), CapDefaultCursorTemplateAdjuster(cap=44902.0), FlaggedDefaultCursorTemplateAdjuster(flags=flags, flag="default-cursor-template-capped", percent=7.4)],
        trace=[],
        floor=2.8,
        ceiling=13437.1,
    )


@dataclass
class DefaultCursorTemplateReport:
    """Totals of default cursor templates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_default_cursor_template_report(
    title: str,
    items: list[DefaultCursorTemplate],
    clock: Clock,
) -> DefaultCursorTemplateReport:
    groups: dict[str, list[DefaultCursorTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCursorTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DefaultCursorTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCursorTemplateDesk:
    """Moves default cursor templates through their life cycle and keeps a journal of what it did."""

    store: DefaultCursorTemplateStore
    validator: DefaultCursorTemplateValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCursorTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor template {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCursorTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCursorTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_cursor_template_desk(
    store: DefaultCursorTemplateStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCursorTemplateDesk:
    return DefaultCursorTemplateDesk(
        store=store,
        validator=default_default_cursor_template_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cursor_template_engine(flags),
    )


def default_cursor_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_default_cursor_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
