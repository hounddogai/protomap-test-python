"""Cursor metrics: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorMetricStatus(StrEnum):
    """Where a cursor metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorMetric:
    """A cursor metric as the cursor team keeps it."""

    code: str
    name: str
    description: str
    accuracy: float
    country: str
    tags: list[str]
    ratio: float
    title: str
    quantity: int
    phone: str
    region: str
    status: CursorMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorMetricStatus) -> bool:
        match self.status:
            case CursorMetricStatus.CREATED:
                match next_:
                    case CursorMetricStatus.RETIRED:
                        return True
                return False
            case CursorMetricStatus.VALIDATED:
                match next_:
                    case CursorMetricStatus.PUBLISHED | CursorMetricStatus.RETIRED:
                        return True
                return False
            case CursorMetricStatus.PUBLISHED:
                return next_ == CursorMetricStatus.RETIRED
        return False

    def move_to(self, next_: CursorMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.quantity) - self.ratio, 2)

    def copy(self) -> CursorMetric:
        return CursorMetric(
            code=self.code,
            name=self.name,
            description=self.description,
            accuracy=self.accuracy,
            country=self.country,
            tags=self.tags,
            ratio=self.ratio,
            title=self.title,
            quantity=self.quantity,
            phone=self.phone,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cursor_metric(code: str, name: str) -> CursorMetric:
    """Starts a cursor metric in status created."""
    return CursorMetric(
        code=code,
        name=name,
        description="",
        accuracy=0.0,
        country="",
        tags=[],
        ratio=0.0,
        title="",
        quantity=0,
        phone="",
        region="",
        status=CursorMetricStatus.CREATED,
    )


class CursorMetricRule(Protocol):
    """A rule a cursor metric must pass. Check returns its problems, or none."""

    def check(self, item: CursorMetric) -> list[str]: ...


@dataclass
class CursorMetricNameLengthRule:
    max_length: int

    def check(self, item: CursorMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorMetricCodePrefixRule:
    prefix: str

    def check(self, item: CursorMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorMetricCodeLengthRule:
    max_length: int

    def check(self, item: CursorMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorMetricTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CursorMetric) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CursorMetricValidator:
    """Runs every rule of a cursor metric."""

    rules: list[CursorMetricRule]

    def validate(self, item: CursorMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_metric_validator() -> CursorMetricValidator:
    return CursorMetricValidator(
        rules=[CursorMetricNameLengthRule(max_length=255), CursorMetricCodePrefixRule(prefix="REF"), CursorMetricCodeLengthRule(max_length=32), CursorMetricTagsLimitRule(max_count=3600, banned=["strict", "pending"])],
    )


class CursorMetricStore(Protocol):
    """Keeps cursor metrics by code."""

    def find(self, code: str) -> CursorMetric | None: ...

    def save(self, item: CursorMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorMetric]: ...


@dataclass
class MemoryCursorMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorMetric]
    order: list[str]

    def find(self, code: str) -> CursorMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorMetric) -> None:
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

    def list(self) -> list[CursorMetric]:
        out: list[CursorMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_metric_store() -> CursorMetricStore:
    return MemoryCursorMetricStore(items={}, order=[])


@dataclass
class CachedCursorMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorMetricStore
    entries: dict[str, CursorMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorMetric]:
        return self.inner.list()


def new_cached_cursor_metric_store(inner: MemoryCursorMetricStore, ttl: int, clock: Clock) -> CursorMetricStore:
    return CachedCursorMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorMetricQuery:
    """Selects cursor metrics. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorMetric]) -> list[CursorMetric]:
        matched: list[CursorMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_metrics(store: CursorMetricStore, query: CursorMetricQuery) -> list[CursorMetric]:
    return query.apply(store.list())


class CursorMetricAdjuster(Protocol):
    """One step of the cursor metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorMetric, value: float) -> float: ...


@dataclass
class RoundingCursorMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorMetricRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: CursorMetric, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TieredCursorMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CursorMetricEngine:
    """Runs the cursor metric steps in order and keeps a trace of each."""

    steps: list[CursorMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CursorMetric) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cursor_metric_engine() -> CursorMetricEngine:
    return CursorMetricEngine(
        steps=[RoundingCursorMetricAdjuster(step=0.05), CursorMetricRatioOffsetAdjuster(weight=1.5), TieredCursorMetricAdjuster(bounds=[4802.0, 8337.0, 8794.0], rates=[0.93, 1.06, 0.84])],
        trace=[],
        floor=2.0,
        ceiling=20739.3,
    )


@dataclass
class CursorMetricView:
    """How screens and exports show a cursor metric."""

    code_text: str
    name_text: str
    description: str
    accuracy: str
    country: str
    ratio: str
    title_text: str
    quantity: str
    phone: str
    region_text: str
    status_label: str


def to_cursor_metric_view(item: CursorMetric) -> CursorMetricView:
    return CursorMetricView(
        code_text=truncate(item.code, 120),
        name_text=truncate(item.name, 40),
        description=item.description,
        accuracy=format(item.accuracy, ".2f"),
        country=item.country,
        ratio=format(item.ratio, ".2f"),
        title_text=item.title,
        quantity=str(item.quantity),
        phone=truncate(item.phone, 80),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_metric_views(items: list[CursorMetric]) -> list[CursorMetricView]:
    views: list[CursorMetricView] = []
    for item in items:
        views.append(to_cursor_metric_view(item))
    return views


def sum_cursor_metric_view(view: CursorMetricView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio)
    parsed_quantity = int(view.quantity)
    return parsed_accuracy + parsed_ratio + float(parsed_quantity)


@dataclass
class CursorMetricDesk:
    """Moves cursor metrics through their life cycle and keeps a journal of what it did."""

    store: CursorMetricStore
    validator: CursorMetricValidator
    clock: Clock
    journal: list[str]
    engine: CursorMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor metric {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_cursor_metric_desk(store: CursorMetricStore, clock: Clock) -> CursorMetricDesk:
    return CursorMetricDesk(
        store=store,
        validator=default_cursor_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_metric_engine(),
    )


def probe_cursor_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_cursor_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_cursor_metric_code(code: str) -> str:
    """Puts a cursor metric code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"
