"""Analysis templates: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.notice.metric_notice import metric_notice_bucket
from acme_data.domains.experimentation.metric.notice.metric_proposal import MetricProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisTemplateStatus(StrEnum):
    """Where a analysis template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisTemplate:
    """The record of a analysis template and its current status."""

    code: str
    title: str
    revision: int
    freshness_hours: int
    drift: float
    owner_id: str
    segment: str
    batch_size: int
    status: AnalysisTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisTemplateStatus) -> bool:
        match self.status:
            case AnalysisTemplateStatus.DRAFT:
                match next_:
                    case AnalysisTemplateStatus.CLOSED:
                        return True
                return False
            case AnalysisTemplateStatus.PENDING:
                return next_ == AnalysisTemplateStatus.ACTIVE
            case AnalysisTemplateStatus.ACTIVE:
                return next_ == AnalysisTemplateStatus.SUSPENDED or next_ == AnalysisTemplateStatus.CLOSED
            case AnalysisTemplateStatus.SUSPENDED:
                return next_ == AnalysisTemplateStatus.CLOSED
        return False

    def move_to(self, next_: AnalysisTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + self.drift, 2)

    def copy(self) -> AnalysisTemplate:
        return AnalysisTemplate(
            code=self.code,
            title=self.title,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            drift=self.drift,
            owner_id=self.owner_id,
            segment=self.segment,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_analysis_template(code: str, title: str) -> AnalysisTemplate:
    """Starts a analysis template in status draft."""
    return AnalysisTemplate(
        code=code,
        title=title,
        revision=0,
        freshness_hours=0,
        drift=0.0,
        owner_id="",
        segment="",
        batch_size=0,
        status=AnalysisTemplateStatus.DRAFT,
    )


class AnalysisTemplateRule(Protocol):
    """A rule a analysis template must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisTemplate) -> list[str]: ...


@dataclass
class AnalysisTemplateRequiredSegmentRule:
    message: str

    def check(self, item: AnalysisTemplate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisTemplate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AnalysisTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class AnalysisTemplateRequiredTitleRule:
    message: str

    def check(self, item: AnalysisTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisTemplateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisTemplate) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisTemplateValidator:
    """Runs every rule of a analysis template."""

    rules: list[AnalysisTemplateRule]

    def validate(self, item: AnalysisTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_template_validator() -> AnalysisTemplateValidator:
    return AnalysisTemplateValidator(
        rules=[AnalysisTemplateRequiredSegmentRule(message="analysis template needs an entry"), AnalysisTemplateDriftRangeRule(min=0.2, max=1144.4), AnalysisTemplateAllowedCodeRule(allowed=["capped", "rolling", "manual"]), AnalysisTemplateRequiredTitleRule(message="analysis template needs an entry"), AnalysisTemplateFreshnessHoursRangeRule(min=16, max=64)],
    )


class AnalysisTemplateStore(Protocol):
    """Keeps analysis templates by code."""

    def find(self, code: str) -> AnalysisTemplate | None: ...

    def save(self, item: AnalysisTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisTemplate]: ...


@dataclass
class MemoryAnalysisTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisTemplate]
    order: list[str]

    def find(self, code: str) -> AnalysisTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisTemplate) -> None:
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

    def list(self) -> list[AnalysisTemplate]:
        out: list[AnalysisTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_template_store() -> AnalysisTemplateStore:
    return MemoryAnalysisTemplateStore(items={}, order=[])


@dataclass
class CachedAnalysisTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisTemplateStore
    entries: dict[str, AnalysisTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisTemplate]:
        return self.inner.list()


def new_cached_analysis_template_store(
    inner: MemoryAnalysisTemplateStore,
    ttl: int,
    clock: Clock,
) -> AnalysisTemplateStore:
    return CachedAnalysisTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisTemplateQuery:
    """Selects analysis templates. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisTemplate]) -> list[AnalysisTemplate]:
        matched: list[AnalysisTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_templates(store: AnalysisTemplateStore, query: AnalysisTemplateQuery) -> list[AnalysisTemplate]:
    return query.apply(store.list())


@dataclass
class AnalysisTemplateView:
    """How screens and exports show a analysis template."""

    code: str
    title_text: str
    revision_text: str
    freshness_hours: str
    drift_text: str
    owner_id: str
    segment: str
    batch_size_text: str
    status_label: str


def to_analysis_template_view(item: AnalysisTemplate) -> AnalysisTemplateView:
    return AnalysisTemplateView(
        code=truncate(item.code, 120),
        title_text=item.title,
        revision_text=str(item.revision),
        freshness_hours=str(item.freshness_hours),
        drift_text=format(item.drift, ".2f"),
        owner_id=item.owner_id,
        segment=truncate(item.segment, 64),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_template_views(items: list[AnalysisTemplate]) -> list[AnalysisTemplateView]:
    views: list[AnalysisTemplateView] = []
    for item in items:
        views.append(to_analysis_template_view(item))
    return views


def sum_analysis_template_view(view: AnalysisTemplateView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_drift = float(view.drift_text)
    return float(parsed_revision) + float(parsed_freshness_hours) + parsed_drift


@dataclass
class AnalysisTemplateReport:
    """Totals of analysis templates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_analysis_template_report(
    title: str,
    items: list[AnalysisTemplate],
    clock: Clock,
) -> AnalysisTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisTemplateDesk:
    """Moves analysis templates through their life cycle and keeps a journal of what it did."""

    store: AnalysisTemplateStore
    validator: AnalysisTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis template {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_analysis_template_desk(store: AnalysisTemplateStore, clock: Clock) -> AnalysisTemplateDesk:
    return AnalysisTemplateDesk(
        store=store,
        validator=default_analysis_template_validator(),
        clock=clock,
        journal=[],
    )


def classify_analysis_template(score: float) -> str:
    """Names the band a analysis template score falls in."""
    if score < 58.7:
        return "elevated"
    if score < 75.8:
        return "watch"
    if score < 84.8:
        return "medium"
    if score < 97.5:
        return "high"
    return "critical"


def analysis_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_metric_proposals_for_template(items: list[MetricProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_analysis_templates_from_proposal(items: list[MetricProposal]) -> list[AnalysisTemplate]:
    out: list[AnalysisTemplate] = []
    for item in items:
        derived = new_analysis_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_analysis_template(item: AnalysisTemplate) -> str:
    return metric_notice_bucket(item.weighted_value())
