"""Strict variant templates: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictVariantTemplateStatus(StrEnum):
    """Where a strict variant template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictVariantTemplate:
    """A strict variant template as the variant team keeps it."""

    code: str
    title: str
    drift: float
    reviewer: str
    duration_minutes: int
    retries: int
    freshness_hours: int
    status: StrictVariantTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantTemplateStatus) -> bool:
        match self.status:
            case StrictVariantTemplateStatus.REQUESTED:
                return next_ == StrictVariantTemplateStatus.REVOKED
            case StrictVariantTemplateStatus.GRANTED:
                match next_:
                    case StrictVariantTemplateStatus.REVOKED:
                        return True
                return False
            case StrictVariantTemplateStatus.REVOKED:
                return next_ == StrictVariantTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: StrictVariantTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.duration_minutes), 2)

    def copy(self) -> StrictVariantTemplate:
        return StrictVariantTemplate(
            code=self.code,
            title=self.title,
            drift=self.drift,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_variant_template(code: str, title: str) -> StrictVariantTemplate:
    """Starts a strict variant template in status requested."""
    return StrictVariantTemplate(
        code=code,
        title=title,
        drift=0.0,
        reviewer="",
        duration_minutes=0,
        retries=0,
        freshness_hours=0,
        status=StrictVariantTemplateStatus.REQUESTED,
    )


class StrictVariantTemplateRule(Protocol):
    """A rule a strict variant template must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantTemplate) -> list[str]: ...


@dataclass
class StrictVariantTemplateReviewerLengthRule:
    max_length: int

    def check(self, item: StrictVariantTemplate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantTemplateCodePrefixRule:
    prefix: str

    def check(self, item: StrictVariantTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictVariantTemplateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictVariantTemplate) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictVariantTemplateRequiredReviewerRule:
    message: str

    def check(self, item: StrictVariantTemplate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantTemplateDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictVariantTemplate) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class StrictVariantTemplateValidator:
    """Runs every rule of a strict variant template."""

    rules: list[StrictVariantTemplateRule]

    def validate(self, item: StrictVariantTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictVariantTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_template_validator() -> StrictVariantTemplateValidator:
    return StrictVariantTemplateValidator(
        rules=[StrictVariantTemplateReviewerLengthRule(max_length=255), StrictVariantTemplateCodePrefixRule(prefix="ACM"), StrictVariantTemplateFreshnessHoursRangeRule(min=3600, max=86400), StrictVariantTemplateRequiredReviewerRule(message="strict variant template needs this field"), StrictVariantTemplateDurationMinutesRangeRule(min=120, max=255)],
    )


class StrictVariantTemplateStore(Protocol):
    """Keeps strict variant templates by code."""

    def find(self, code: str) -> StrictVariantTemplate | None: ...

    def save(self, item: StrictVariantTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictVariantTemplate]: ...


@dataclass
class MemoryStrictVariantTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictVariantTemplate]
    order: list[str]

    def find(self, code: str) -> StrictVariantTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictVariantTemplate) -> None:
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

    def list(self) -> list[StrictVariantTemplate]:
        out: list[StrictVariantTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_variant_template_store() -> StrictVariantTemplateStore:
    return MemoryStrictVariantTemplateStore(items={}, order=[])


@dataclass
class CachedStrictVariantTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictVariantTemplateStore
    entries: dict[str, StrictVariantTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictVariantTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictVariantTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictVariantTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictVariantTemplate]:
        return self.inner.list()


def new_cached_strict_variant_template_store(
    inner: MemoryStrictVariantTemplateStore,
    ttl: int,
    clock: Clock,
) -> StrictVariantTemplateStore:
    return CachedStrictVariantTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictVariantTemplateQuery:
    """Selects strict variant templates. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictVariantTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictVariantTemplate]) -> list[StrictVariantTemplate]:
        matched: list[StrictVariantTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_variant_templates(
    store: StrictVariantTemplateStore,
    query: StrictVariantTemplateQuery,
) -> list[StrictVariantTemplate]:
    return query.apply(store.list())


@dataclass
class StrictVariantTemplateView:
    """How screens and exports show a strict variant template."""

    code_text: str
    title: str
    drift: str
    reviewer: str
    duration_minutes_text: str
    retries: str
    freshness_hours: str
    status_label: str


def to_strict_variant_template_view(item: StrictVariantTemplate) -> StrictVariantTemplateView:
    return StrictVariantTemplateView(
        code_text=item.code,
        title=truncate(item.title, 40),
        drift=format(item.drift, ".2f"),
        reviewer=item.reviewer,
        duration_minutes_text=str(item.duration_minutes),
        retries=str(item.retries),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_strict_variant_template_views(items: list[StrictVariantTemplate]) -> list[StrictVariantTemplateView]:
    views: list[StrictVariantTemplateView] = []
    for item in items:
        views.append(to_strict_variant_template_view(item))
    return views


def sum_strict_variant_template_view(view: StrictVariantTemplateView) -> float:
    parsed_drift = float(view.drift)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_retries = int(view.retries)
    return parsed_drift + float(parsed_duration_minutes) + float(parsed_retries)


@dataclass
class StrictVariantTemplateReport:
    """Totals of strict variant templates by title."""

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


def build_strict_variant_template_report(
    title: str,
    items: list[StrictVariantTemplate],
    clock: Clock,
) -> StrictVariantTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return StrictVariantTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_variant_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_variant_template(score: float) -> str:
    """Names the band a strict variant template score falls in."""
    if score < 14.8:
        return "high"
    if score < 27.4:
        return "watch"
    if score < 58.9:
        return "ok"
    if score < 62.9:
        return "low"
    return "critical"
