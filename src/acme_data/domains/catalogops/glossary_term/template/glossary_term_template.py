"""Glossary term templates: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermTemplateStatus(StrEnum):
    """Where a glossary term template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermTemplate:
    """One glossary term template, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    dataset_id: str
    ceiling: float
    retries: int
    status: GlossaryTermTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermTemplateStatus) -> bool:
        match self.status:
            case GlossaryTermTemplateStatus.OPEN:
                match next_:
                    case GlossaryTermTemplateStatus.REOPENED:
                        return True
                return False
            case GlossaryTermTemplateStatus.IN_REVIEW:
                return next_ == GlossaryTermTemplateStatus.ARCHIVED
            case GlossaryTermTemplateStatus.RESOLVED:
                return next_ == GlossaryTermTemplateStatus.REOPENED or next_ == GlossaryTermTemplateStatus.ARCHIVED
            case GlossaryTermTemplateStatus.REOPENED:
                match next_:
                    case GlossaryTermTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'glossary term template'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.ceiling - float(self.retries), 2)

    def copy(self) -> GlossaryTermTemplate:
        return GlossaryTermTemplate(
            code=self.code,
            label=self.label,
            column=self.column,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_glossary_term_template(code: str, label: str) -> GlossaryTermTemplate:
    """Starts a glossary term template in status open."""
    return GlossaryTermTemplate(
        code=code,
        label=label,
        column="",
        dataset_id="",
        ceiling=0.0,
        retries=0,
        status=GlossaryTermTemplateStatus.OPEN,
    )


class GlossaryTermTemplateRule(Protocol):
    """A rule a glossary term template must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermTemplate) -> list[str]: ...


@dataclass
class GlossaryTermTemplateRequiredLabelRule:
    message: str

    def check(self, item: GlossaryTermTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTemplateRequiredColumnRule:
    message: str

    def check(self, item: GlossaryTermTemplate) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTemplateLabelLengthRule:
    max_length: int

    def check(self, item: GlossaryTermTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermTemplateCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermTemplateRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermTemplateValidator:
    """Runs every rule of a glossary term template."""

    rules: list[GlossaryTermTemplateRule]

    def validate(self, item: GlossaryTermTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_template_validator() -> GlossaryTermTemplateValidator:
    return GlossaryTermTemplateValidator(
        rules=[GlossaryTermTemplateRequiredLabelRule(message="glossary term template needs a value"), GlossaryTermTemplateRequiredColumnRule(message="glossary term template needs a value"), GlossaryTermTemplateLabelLengthRule(max_length=3600), GlossaryTermTemplateCodeLengthRule(max_length=255), GlossaryTermTemplateRequiredCodeRule(message="glossary term template needs this field")],
    )


class GlossaryTermTemplateStore(Protocol):
    """Keeps glossary term templates by code."""

    def find(self, code: str) -> GlossaryTermTemplate | None: ...

    def save(self, item: GlossaryTermTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermTemplate]: ...


@dataclass
class MemoryGlossaryTermTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermTemplate]
    order: list[str]

    def find(self, code: str) -> GlossaryTermTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermTemplate) -> None:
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

    def list(self) -> list[GlossaryTermTemplate]:
        out: list[GlossaryTermTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_template_store() -> GlossaryTermTemplateStore:
    return MemoryGlossaryTermTemplateStore(items={}, order=[])


@dataclass
class CachedGlossaryTermTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermTemplateStore
    entries: dict[str, GlossaryTermTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermTemplate]:
        return self.inner.list()


def new_cached_glossary_term_template_store(
    inner: MemoryGlossaryTermTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermTemplateStore:
    return CachedGlossaryTermTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermTemplateQuery:
    """Selects glossary term templates. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermTemplate]) -> list[GlossaryTermTemplate]:
        matched: list[GlossaryTermTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_templates(
    store: GlossaryTermTemplateStore,
    query: GlossaryTermTemplateQuery,
) -> list[GlossaryTermTemplate]:
    return query.apply(store.list())


class GlossaryTermTemplateAdjuster(Protocol):
    """One step of the glossary term template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float: ...


@dataclass
class LabelGlossaryTermTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermTemplateRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingGlossaryTermTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlossaryTermTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlossaryTermTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlossaryTermTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermTemplateEngine:
    """Runs the glossary term template steps in order and keeps a trace of each."""

    steps: list[GlossaryTermTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermTemplate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_template_engine() -> GlossaryTermTemplateEngine:
    return GlossaryTermTemplateEngine(
        steps=[LabelGlossaryTermTemplateAdjuster(factors={"retail": 0.94}), GlossaryTermTemplateRetriesOffsetAdjuster(weight=1.54), RoundingGlossaryTermTemplateAdjuster(step=5.0), CapGlossaryTermTemplateAdjuster(cap=37716.0), TieredGlossaryTermTemplateAdjuster(bounds=[12.0, 468.0, 5354.0, 5687.0], rates=[1.13, 0.86, 1.08, 1.07]), MinimumGlossaryTermTemplateAdjuster(minimum=47.9)],
        trace=[],
        floor=0.3,
        ceiling=29568.5,
    )


@dataclass
class GlossaryTermTemplateView:
    """How screens and exports show a glossary term template."""

    code_text: str
    label: str
    column: str
    dataset_id: str
    ceiling: str
    retries: str
    status_label: str


def to_glossary_term_template_view(item: GlossaryTermTemplate) -> GlossaryTermTemplateView:
    return GlossaryTermTemplateView(
        code_text=item.code,
        label=item.label,
        column=item.column,
        dataset_id=truncate(item.dataset_id, 40),
        ceiling=format(item.ceiling, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_template_views(items: list[GlossaryTermTemplate]) -> list[GlossaryTermTemplateView]:
    views: list[GlossaryTermTemplateView] = []
    for item in items:
        views.append(to_glossary_term_template_view(item))
    return views


def sum_glossary_term_template_view(view: GlossaryTermTemplateView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_retries = int(view.retries)
    return parsed_ceiling + float(parsed_retries)


@dataclass
class GlossaryTermTemplateReport:
    """Totals of glossary term templates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_glossary_term_template_report(
    title: str,
    items: list[GlossaryTermTemplate],
    clock: Clock,
) -> GlossaryTermTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_glossary_term_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
