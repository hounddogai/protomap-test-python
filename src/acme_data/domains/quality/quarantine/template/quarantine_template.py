"""Quarantine templates: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineTemplateStatus(StrEnum):
    """Where a quarantine template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineTemplate:
    """A quarantine template. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    watermark: int
    approved: bool
    tags: list[str]
    limit: int
    score: float
    ratio: float
    status: QuarantineTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineTemplateStatus) -> bool:
        match self.status:
            case QuarantineTemplateStatus.OPEN:
                return next_ == QuarantineTemplateStatus.IN_REVIEW or next_ == QuarantineTemplateStatus.ARCHIVED
            case QuarantineTemplateStatus.IN_REVIEW:
                return next_ == QuarantineTemplateStatus.REOPENED
            case QuarantineTemplateStatus.RESOLVED:
                match next_:
                    case QuarantineTemplateStatus.REOPENED | QuarantineTemplateStatus.ARCHIVED:
                        return True
                return False
            case QuarantineTemplateStatus.REOPENED:
                return next_ == QuarantineTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: QuarantineTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine template'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.retries) * float(self.watermark), 2)

    def copy(self) -> QuarantineTemplate:
        return QuarantineTemplate(
            code=self.code,
            name=self.name,
            retries=self.retries,
            watermark=self.watermark,
            approved=self.approved,
            tags=self.tags,
            limit=self.limit,
            score=self.score,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_quarantine_template(code: str, name: str) -> QuarantineTemplate:
    """Starts a quarantine template in status open."""
    return QuarantineTemplate(
        code=code,
        name=name,
        retries=0,
        watermark=0,
        approved=False,
        tags=[],
        limit=0,
        score=0.0,
        ratio=0.0,
        status=QuarantineTemplateStatus.OPEN,
    )


class QuarantineTemplateRule(Protocol):
    """A rule a quarantine template must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineTemplate) -> list[str]: ...


@dataclass
class QuarantineTemplateRequiredNameRule:
    message: str

    def check(self, item: QuarantineTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineTemplateTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: QuarantineTemplate) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class QuarantineTemplateNameLengthRule:
    max_length: int

    def check(self, item: QuarantineTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineTemplateValidator:
    """Runs every rule of a quarantine template."""

    rules: list[QuarantineTemplateRule]

    def validate(self, item: QuarantineTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_template_validator() -> QuarantineTemplateValidator:
    return QuarantineTemplateValidator(
        rules=[QuarantineTemplateRequiredNameRule(message="quarantine template needs this field"), QuarantineTemplateTagsLimitRule(max_count=3600, banned=["legacy", "legacy"]), QuarantineTemplateNameLengthRule(max_length=16)],
    )


class QuarantineTemplateStore(Protocol):
    """Keeps quarantine templates by code."""

    def find(self, code: str) -> QuarantineTemplate | None: ...

    def save(self, item: QuarantineTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineTemplate]: ...


@dataclass
class MemoryQuarantineTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineTemplate]
    order: list[str]

    def find(self, code: str) -> QuarantineTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineTemplate) -> None:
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

    def list(self) -> list[QuarantineTemplate]:
        out: list[QuarantineTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_template_store() -> QuarantineTemplateStore:
    return MemoryQuarantineTemplateStore(items={}, order=[])


@dataclass
class CachedQuarantineTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineTemplateStore
    entries: dict[str, QuarantineTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineTemplate]:
        return self.inner.list()


def new_cached_quarantine_template_store(
    inner: MemoryQuarantineTemplateStore,
    ttl: int,
    clock: Clock,
) -> QuarantineTemplateStore:
    return CachedQuarantineTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineTemplateQuery:
    """Selects quarantine templates. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineTemplate]) -> list[QuarantineTemplate]:
        matched: list[QuarantineTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_templates(
    store: QuarantineTemplateStore,
    query: QuarantineTemplateQuery,
) -> list[QuarantineTemplate]:
    return query.apply(store.list())


class QuarantineTemplateStep(Protocol):
    """One step of the quarantine template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineTemplate, value: float) -> float: ...


@dataclass
class MinimumQuarantineTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQuarantineTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQuarantineTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameQuarantineTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQuarantineTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQuarantineTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantineTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QuarantineTemplateEngine:
    """Runs the quarantine template steps in order and keeps a trace of each."""

    steps: list[QuarantineTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineTemplate) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_template_engine(flags: Registry) -> QuarantineTemplateEngine:
    return QuarantineTemplateEngine(
        steps=[MinimumQuarantineTemplateAdjuster(minimum=1.3), PercentQuarantineTemplateAdjuster(percent=-20.1), FlaggedQuarantineTemplateAdjuster(flags=flags, flag="quarantine-template-global", percent=7.2), NameQuarantineTemplateAdjuster(factors={"west": 0.74, "north": 1.33}), CapQuarantineTemplateAdjuster(cap=23733.0), RoundingQuarantineTemplateAdjuster(step=0.25)],
        trace=[],
        floor=1.9,
        ceiling=71503.0,
    )


@dataclass
class QuarantineTemplateView:
    """How screens and exports show a quarantine template."""

    code_text: str
    name: str
    retries_text: str
    watermark: str
    approved_text: str
    limit: str
    score_text: str
    ratio: str
    status_label: str


def to_quarantine_template_view(item: QuarantineTemplate) -> QuarantineTemplateView:
    return QuarantineTemplateView(
        code_text=item.code,
        name=truncate(item.name, 64),
        retries_text=str(item.retries),
        watermark=str(item.watermark),
        approved_text=f"{item.approved}",
        limit=str(item.limit),
        score_text=format(item.score, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_template_views(items: list[QuarantineTemplate]) -> list[QuarantineTemplateView]:
    views: list[QuarantineTemplateView] = []
    for item in items:
        views.append(to_quarantine_template_view(item))
    return views


def sum_quarantine_template_view(view: QuarantineTemplateView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_watermark = int(view.watermark)
    parsed_limit = int(view.limit)
    return float(parsed_retries) + float(parsed_watermark) + float(parsed_limit)


@dataclass
class QuarantineTemplateReport:
    """Totals of quarantine templates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_quarantine_template_report(
    title: str,
    items: list[QuarantineTemplate],
    clock: Clock,
) -> QuarantineTemplateReport:
    groups: dict[str, list[QuarantineTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return QuarantineTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_quarantine_template_code(code: str) -> str:
    """Puts a quarantine template code in its canonical QT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QT-"):
        return clean
    return f"QT-{clean.replace(' ', '-')}"


def quarantine_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_quarantine_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
