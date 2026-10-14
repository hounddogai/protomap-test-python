"""Primary export templates: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryExportTemplateStatus(StrEnum):
    """Where a primary export template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryExportTemplate:
    """A primary export template. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    tags: list[str]
    duration_minutes: int
    ceiling: float
    title: str
    status: PrimaryExportTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportTemplateStatus) -> bool:
        match self.status:
            case PrimaryExportTemplateStatus.PROPOSED:
                match next_:
                    case PrimaryExportTemplateStatus.REJECTED | PrimaryExportTemplateStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryExportTemplateStatus.APPROVED:
                match next_:
                    case PrimaryExportTemplateStatus.REJECTED | PrimaryExportTemplateStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryExportTemplateStatus.REJECTED:
                return next_ == PrimaryExportTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryExportTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.ceiling, 2)

    def copy(self) -> PrimaryExportTemplate:
        return PrimaryExportTemplate(
            code=self.code,
            name=self.name,
            locale=self.locale,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_export_template(code: str, name: str) -> PrimaryExportTemplate:
    """Starts a primary export template in status proposed."""
    return PrimaryExportTemplate(
        code=code,
        name=name,
        locale="",
        tags=[],
        duration_minutes=0,
        ceiling=0.0,
        title="",
        status=PrimaryExportTemplateStatus.PROPOSED,
    )


class PrimaryExportTemplateRule(Protocol):
    """A rule a primary export template must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportTemplate) -> list[str]: ...


@dataclass
class PrimaryExportTemplateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExportTemplate) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExportTemplateNameLengthRule:
    max_length: int

    def check(self, item: PrimaryExportTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportTemplateTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryExportTemplate) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryExportTemplateAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: PrimaryExportTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is expired"]
        return []


@dataclass
class PrimaryExportTemplateDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExportTemplate) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExportTemplateValidator:
    """Runs every rule of a primary export template."""

    rules: list[PrimaryExportTemplateRule]

    def validate(self, item: PrimaryExportTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExportTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_template_validator() -> PrimaryExportTemplateValidator:
    return PrimaryExportTemplateValidator(
        rules=[PrimaryExportTemplateCeilingRangeRule(min=3.2, max=3173.7), PrimaryExportTemplateNameLengthRule(max_length=3600), PrimaryExportTemplateTagsLimitRule(max_count=120, banned=["batched", "primary"]), PrimaryExportTemplateAllowedLocaleRule(allowed=[]), PrimaryExportTemplateDurationMinutesRangeRule(min=1000, max=3600)],
    )


class PrimaryExportTemplateStore(Protocol):
    """Keeps primary export templates by code."""

    def find(self, code: str) -> PrimaryExportTemplate | None: ...

    def save(self, item: PrimaryExportTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExportTemplate]: ...


@dataclass
class MemoryPrimaryExportTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExportTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryExportTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExportTemplate) -> None:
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

    def list(self) -> list[PrimaryExportTemplate]:
        out: list[PrimaryExportTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_export_template_store() -> PrimaryExportTemplateStore:
    return MemoryPrimaryExportTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryExportTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExportTemplateStore
    entries: dict[str, PrimaryExportTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExportTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExportTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExportTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExportTemplate]:
        return self.inner.list()


def new_cached_primary_export_template_store(
    inner: MemoryPrimaryExportTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExportTemplateStore:
    return CachedPrimaryExportTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExportTemplateQuery:
    """Selects primary export templates. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExportTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExportTemplate]) -> list[PrimaryExportTemplate]:
        matched: list[PrimaryExportTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_export_templates(
    store: PrimaryExportTemplateStore,
    query: PrimaryExportTemplateQuery,
) -> list[PrimaryExportTemplate]:
    return query.apply(store.list())


class PrimaryExportTemplateAdjuster(Protocol):
    """One step of the primary export template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExportTemplate, value: float) -> float: ...


@dataclass
class CapPrimaryExportTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryExportTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryExportTemplateCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PrimaryExportTemplate, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedPrimaryExportTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryExportTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryExportTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExportTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryExportTemplateEngine:
    """Runs the primary export template steps in order and keeps a trace of each."""

    steps: list[PrimaryExportTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryExportTemplate) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PrimaryExportTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_export_template_engine(flags: Registry) -> PrimaryExportTemplateEngine:
    return PrimaryExportTemplateEngine(
        steps=[CapPrimaryExportTemplateAdjuster(cap=42680.0), PrimaryExportTemplateCeilingOffsetAdjuster(weight=1.3), FlaggedPrimaryExportTemplateAdjuster(flags=flags, flag="primary-export-template-seasonal", percent=2.6), MinimumPrimaryExportTemplateAdjuster(minimum=38.4)],
        trace=[],
        floor=4.2,
        ceiling=75403.1,
    )


@dataclass
class PrimaryExportTemplateView:
    """How screens and exports show a primary export template."""

    code_text: str
    name_text: str
    locale: str
    duration_minutes: str
    ceiling: str
    title: str
    status_label: str


def to_primary_export_template_view(item: PrimaryExportTemplate) -> PrimaryExportTemplateView:
    return PrimaryExportTemplateView(
        code_text=item.code,
        name_text=item.name,
        locale=truncate(item.locale, 80),
        duration_minutes=str(item.duration_minutes),
        ceiling=format(item.ceiling, ".2f"),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_template_views(items: list[PrimaryExportTemplate]) -> list[PrimaryExportTemplateView]:
    views: list[PrimaryExportTemplateView] = []
    for item in items:
        views.append(to_primary_export_template_view(item))
    return views


def sum_primary_export_template_view(view: PrimaryExportTemplateView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + parsed_ceiling


@dataclass
class PrimaryExportTemplateReport:
    """Totals of primary export templates by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_primary_export_template_report(
    title: str,
    items: list[PrimaryExportTemplate],
    clock: Clock,
) -> PrimaryExportTemplateReport:
    groups: dict[str, list[PrimaryExportTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryExportTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return PrimaryExportTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_export_template_code(code: str) -> str:
    """Puts a primary export template code in its canonical PET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PET-"):
        return clean
    return f"PET-{clean.replace(' ', '-')}"


def primary_export_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_export_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76213.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76213.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_export_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
