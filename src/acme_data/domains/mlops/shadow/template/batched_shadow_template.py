"""Batched shadow templates: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedShadowTemplateStatus(StrEnum):
    """Where a batched shadow template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedShadowTemplate:
    """A batched shadow template as the shadow team keeps it."""

    code: str
    label: str
    threshold: float
    drift: float
    maximum: float
    visible: bool
    column: str
    ratio: float
    notes: str
    attempts: int
    owner_team: str
    status: BatchedShadowTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedShadowTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedShadowTemplateStatus) -> bool:
        match self.status:
            case BatchedShadowTemplateStatus.OPEN:
                return next_ == BatchedShadowTemplateStatus.IN_REVIEW or next_ == BatchedShadowTemplateStatus.REOPENED
            case BatchedShadowTemplateStatus.IN_REVIEW:
                match next_:
                    case BatchedShadowTemplateStatus.RESOLVED | BatchedShadowTemplateStatus.REOPENED:
                        return True
                return False
            case BatchedShadowTemplateStatus.RESOLVED:
                return next_ == BatchedShadowTemplateStatus.REOPENED
            case BatchedShadowTemplateStatus.REOPENED:
                return next_ == BatchedShadowTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedShadowTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched shadow template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(self.drift * self.threshold, 2)

    def copy(self) -> BatchedShadowTemplate:
        return BatchedShadowTemplate(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            drift=self.drift,
            maximum=self.maximum,
            visible=self.visible,
            column=self.column,
            ratio=self.ratio,
            notes=self.notes,
            attempts=self.attempts,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_shadow_template(code: str, label: str) -> BatchedShadowTemplate:
    """Starts a batched shadow template in status open."""
    return BatchedShadowTemplate(
        code=code,
        label=label,
        threshold=0.0,
        drift=0.0,
        maximum=0.0,
        visible=False,
        column="",
        ratio=0.0,
        notes="",
        attempts=0,
        owner_team="",
        status=BatchedShadowTemplateStatus.OPEN,
    )


class BatchedShadowTemplateRule(Protocol):
    """A rule a batched shadow template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedShadowTemplate) -> list[str]: ...


@dataclass
class BatchedShadowTemplateRequiredColumnRule:
    message: str

    def check(self, item: BatchedShadowTemplate) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowTemplateLabelLengthRule:
    max_length: int

    def check(self, item: BatchedShadowTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedShadowTemplateColumnLengthRule:
    max_length: int

    def check(self, item: BatchedShadowTemplate) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedShadowTemplateRequiredCodeRule:
    message: str

    def check(self, item: BatchedShadowTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: BatchedShadowTemplate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class BatchedShadowTemplateValidator:
    """Runs every rule of a batched shadow template."""

    rules: list[BatchedShadowTemplateRule]

    def validate(self, item: BatchedShadowTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedShadowTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedShadowTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_shadow_template_validator() -> BatchedShadowTemplateValidator:
    return BatchedShadowTemplateValidator(
        rules=[BatchedShadowTemplateRequiredColumnRule(message="batched shadow template needs an entry"), BatchedShadowTemplateLabelLengthRule(max_length=120), BatchedShadowTemplateColumnLengthRule(max_length=80), BatchedShadowTemplateRequiredCodeRule(message="batched shadow template needs an entry"), BatchedShadowTemplateDriftRangeRule(min=3.9, max=435.7)],
    )


class BatchedShadowTemplateStore(Protocol):
    """Keeps batched shadow templates by code."""

    def find(self, code: str) -> BatchedShadowTemplate | None: ...

    def save(self, item: BatchedShadowTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedShadowTemplate]: ...


@dataclass
class MemoryBatchedShadowTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedShadowTemplate]
    order: list[str]

    def find(self, code: str) -> BatchedShadowTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedShadowTemplate) -> None:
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

    def list(self) -> list[BatchedShadowTemplate]:
        out: list[BatchedShadowTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_shadow_template_store() -> BatchedShadowTemplateStore:
    return MemoryBatchedShadowTemplateStore(items={}, order=[])


@dataclass
class CachedBatchedShadowTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedShadowTemplateStore
    entries: dict[str, BatchedShadowTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedShadowTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedShadowTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedShadowTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedShadowTemplate]:
        return self.inner.list()


def new_cached_batched_shadow_template_store(
    inner: MemoryBatchedShadowTemplateStore,
    ttl: int,
    clock: Clock,
) -> BatchedShadowTemplateStore:
    return CachedBatchedShadowTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedShadowTemplateQuery:
    """Selects batched shadow templates. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedShadowTemplate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedShadowTemplate]) -> list[BatchedShadowTemplate]:
        matched: list[BatchedShadowTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_shadow_templates(
    store: BatchedShadowTemplateStore,
    query: BatchedShadowTemplateQuery,
) -> list[BatchedShadowTemplate]:
    return query.apply(store.list())


class BatchedShadowTemplateFactor(Protocol):
    """One step of the batched shadow template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedShadowTemplate, value: float) -> float: ...


@dataclass
class MinimumBatchedShadowTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedShadowTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedShadowTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedShadowTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedShadowTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedShadowTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedShadowTemplateEngine:
    """Runs the batched shadow template steps in order and keeps a trace of each."""

    steps: list[BatchedShadowTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedShadowTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedShadowTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_shadow_template_engine() -> BatchedShadowTemplateEngine:
    return BatchedShadowTemplateEngine(
        steps=[MinimumBatchedShadowTemplateAdjuster(minimum=15.3), PercentBatchedShadowTemplateAdjuster(percent=-0.5), CapBatchedShadowTemplateAdjuster(cap=15296.0)],
        trace=[],
        floor=1.8,
        ceiling=52749.9,
    )


@dataclass
class BatchedShadowTemplateView:
    """How screens and exports show a batched shadow template."""

    code: str
    label: str
    threshold: str
    drift_text: str
    maximum: str
    visible_text: str
    column_text: str
    ratio: str
    notes: str
    attempts: str
    owner_team_text: str
    status_label: str


def to_batched_shadow_template_view(item: BatchedShadowTemplate) -> BatchedShadowTemplateView:
    return BatchedShadowTemplateView(
        code=truncate(item.code, 120),
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        drift_text=format(item.drift, ".2f"),
        maximum=format(item.maximum, ".2f"),
        visible_text=f"{item.visible}",
        column_text=item.column,
        ratio=format(item.ratio, ".2f"),
        notes=item.notes,
        attempts=str(item.attempts),
        owner_team_text=truncate(item.owner_team, 64),
        status_label=f"{item.status}".upper(),
    )


def to_batched_shadow_template_views(items: list[BatchedShadowTemplate]) -> list[BatchedShadowTemplateView]:
    views: list[BatchedShadowTemplateView] = []
    for item in items:
        views.append(to_batched_shadow_template_view(item))
    return views


def sum_batched_shadow_template_view(view: BatchedShadowTemplateView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_drift = float(view.drift_text)
    parsed_maximum = float(view.maximum)
    return parsed_threshold + parsed_drift + parsed_maximum


@dataclass
class BatchedShadowTemplateReport:
    """Totals of batched shadow templates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_shadow_template_report(
    title: str,
    items: list[BatchedShadowTemplate],
    clock: Clock,
) -> BatchedShadowTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedShadowTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_shadow_template(score: float) -> str:
    """Names the band a batched shadow template score falls in."""
    if score < 68.3:
        return "minimal"
    if score < 93.5:
        return "watch"
    return "ok"


def batched_shadow_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
