"""Tiered chargeback templates: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredChargebackTemplateStatus(StrEnum):
    """Where a tiered chargeback template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredChargebackTemplate:
    """A tiered chargeback template. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    locale: str
    channel: str
    reviewer: str
    floor_value: float
    discount: float
    amount: float
    owner_team: str
    description: str
    status: TieredChargebackTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredChargebackTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredChargebackTemplateStatus) -> bool:
        match self.status:
            case TieredChargebackTemplateStatus.OPEN:
                match next_:
                    case TieredChargebackTemplateStatus.RESOLVED | TieredChargebackTemplateStatus.ARCHIVED:
                        return True
                return False
            case TieredChargebackTemplateStatus.IN_REVIEW:
                return next_ == TieredChargebackTemplateStatus.RESOLVED or next_ == TieredChargebackTemplateStatus.ARCHIVED
            case TieredChargebackTemplateStatus.RESOLVED:
                match next_:
                    case TieredChargebackTemplateStatus.REOPENED:
                        return True
                return False
            case TieredChargebackTemplateStatus.REOPENED:
                return next_ == TieredChargebackTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredChargebackTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered chargeback template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered chargeback template'} {self.code}"

    def net_total(self) -> float:
        return round(self.floor_value - self.discount, 2)

    def copy(self) -> TieredChargebackTemplate:
        return TieredChargebackTemplate(
            code=self.code,
            label=self.label,
            column=self.column,
            locale=self.locale,
            channel=self.channel,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            discount=self.discount,
            amount=self.amount,
            owner_team=self.owner_team,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_chargeback_template(code: str, label: str) -> TieredChargebackTemplate:
    """Starts a tiered chargeback template in status open."""
    return TieredChargebackTemplate(
        code=code,
        label=label,
        column="",
        locale="",
        channel="",
        reviewer="",
        floor_value=0.0,
        discount=0.0,
        amount=0.0,
        owner_team="",
        description="",
        status=TieredChargebackTemplateStatus.OPEN,
    )


class TieredChargebackTemplateRule(Protocol):
    """A rule a tiered chargeback template must pass. Check returns its problems, or none."""

    def check(self, item: TieredChargebackTemplate) -> list[str]: ...


@dataclass
class TieredChargebackTemplateColumnLengthRule:
    max_length: int

    def check(self, item: TieredChargebackTemplate) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredChargebackTemplateRequiredLocaleRule:
    message: str

    def check(self, item: TieredChargebackTemplate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredChargebackTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class TieredChargebackTemplateValidator:
    """Runs every rule of a tiered chargeback template."""

    rules: list[TieredChargebackTemplateRule]

    def validate(self, item: TieredChargebackTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredChargebackTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredChargebackTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_chargeback_template_validator() -> TieredChargebackTemplateValidator:
    return TieredChargebackTemplateValidator(
        rules=[TieredChargebackTemplateColumnLengthRule(max_length=3600), TieredChargebackTemplateRequiredLocaleRule(message="tiered chargeback template needs a value"), TieredChargebackTemplateAllowedCodeRule(allowed=["regional", "adaptive", "adaptive"])],
    )


class TieredChargebackTemplateStore(Protocol):
    """Keeps tiered chargeback templates by code."""

    def find(self, code: str) -> TieredChargebackTemplate | None: ...

    def save(self, item: TieredChargebackTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredChargebackTemplate]: ...


@dataclass
class MemoryTieredChargebackTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredChargebackTemplate]
    order: list[str]

    def find(self, code: str) -> TieredChargebackTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredChargebackTemplate) -> None:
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

    def list(self) -> list[TieredChargebackTemplate]:
        out: list[TieredChargebackTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_chargeback_template_store() -> TieredChargebackTemplateStore:
    return MemoryTieredChargebackTemplateStore(items={}, order=[])


@dataclass
class CachedTieredChargebackTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredChargebackTemplateStore
    entries: dict[str, TieredChargebackTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredChargebackTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredChargebackTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredChargebackTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredChargebackTemplate]:
        return self.inner.list()


def new_cached_tiered_chargeback_template_store(
    inner: MemoryTieredChargebackTemplateStore,
    ttl: int,
    clock: Clock,
) -> TieredChargebackTemplateStore:
    return CachedTieredChargebackTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredChargebackTemplateQuery:
    """Selects tiered chargeback templates. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredChargebackTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredChargebackTemplate]) -> list[TieredChargebackTemplate]:
        matched: list[TieredChargebackTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_chargeback_templates(
    store: TieredChargebackTemplateStore,
    query: TieredChargebackTemplateQuery,
) -> list[TieredChargebackTemplate]:
    return query.apply(store.list())


class TieredChargebackTemplateAdjuster(Protocol):
    """One step of the tiered chargeback template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float: ...


@dataclass
class RoundingTieredChargebackTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredChargebackTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredChargebackTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredChargebackTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredChargebackTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredChargebackTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackTemplateEngine:
    """Runs the tiered chargeback template steps in order and keeps a trace of each."""

    steps: list[TieredChargebackTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredChargebackTemplate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredChargebackTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_chargeback_template_engine(flags: Registry) -> TieredChargebackTemplateEngine:
    return TieredChargebackTemplateEngine(
        steps=[RoundingTieredChargebackTemplateAdjuster(step=5.0), FlaggedTieredChargebackTemplateAdjuster(flags=flags, flag="tiered-chargeback-template-capped", percent=-8.4), CapTieredChargebackTemplateAdjuster(cap=33572.0), MinimumTieredChargebackTemplateAdjuster(minimum=17.5), PercentTieredChargebackTemplateAdjuster(percent=14.6)],
        trace=[],
        floor=3.0,
        ceiling=21040.6,
    )


@dataclass
class TieredChargebackTemplateView:
    """How screens and exports show a tiered chargeback template."""

    code_text: str
    label: str
    column_text: str
    locale: str
    channel: str
    reviewer: str
    floor_value_text: str
    discount_text: str
    amount_text: str
    owner_team: str
    description: str
    status_label: str


def to_tiered_chargeback_template_view(item: TieredChargebackTemplate) -> TieredChargebackTemplateView:
    return TieredChargebackTemplateView(
        code_text=item.code,
        label=item.label,
        column_text=truncate(item.column, 64),
        locale=item.locale,
        channel=item.channel,
        reviewer=item.reviewer,
        floor_value_text=format(item.floor_value, ".2f"),
        discount_text=format(item.discount, ".2f"),
        amount_text=format(item.amount, ".2f"),
        owner_team=item.owner_team,
        description=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_chargeback_template_views(
    items: list[TieredChargebackTemplate],
) -> list[TieredChargebackTemplateView]:
    views: list[TieredChargebackTemplateView] = []
    for item in items:
        views.append(to_tiered_chargeback_template_view(item))
    return views


def sum_tiered_chargeback_template_view(view: TieredChargebackTemplateView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_discount = float(view.discount_text)
    parsed_amount = float(view.amount_text)
    return parsed_floor_value + parsed_discount + parsed_amount


@dataclass
class TieredChargebackTemplateReport:
    """Totals of tiered chargeback templates by locale."""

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


def build_tiered_chargeback_template_report(
    title: str,
    items: list[TieredChargebackTemplate],
    clock: Clock,
) -> TieredChargebackTemplateReport:
    groups: dict[str, list[TieredChargebackTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredChargebackTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return TieredChargebackTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_chargeback_template(score: float) -> str:
    """Names the band a tiered chargeback template score falls in."""
    if score < 52.4:
        return "critical"
    if score < 59.6:
        return "elevated"
    if score < 83.0:
        return "minimal"
    return "high"


def tiered_chargeback_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2738.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2738.0:
            break
        spent += amount
        accepted += 1
    return accepted
