"""Default export bundles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExportBundleStatus(StrEnum):
    """Where a default export bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultExportBundle:
    """A default export bundle. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    active: bool
    discount: float
    feature_name: str
    approved: bool
    status: DefaultExportBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportBundleStatus) -> bool:
        match self.status:
            case DefaultExportBundleStatus.PLANNED:
                match next_:
                    case DefaultExportBundleStatus.CANCELLED:
                        return True
                return False
            case DefaultExportBundleStatus.SCHEDULED:
                match next_:
                    case DefaultExportBundleStatus.COMPLETED | DefaultExportBundleStatus.CANCELLED:
                        return True
                return False
            case DefaultExportBundleStatus.IN_PROGRESS:
                match next_:
                    case DefaultExportBundleStatus.COMPLETED:
                        return True
                return False
            case DefaultExportBundleStatus.COMPLETED:
                return next_ == DefaultExportBundleStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultExportBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default export bundle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> DefaultExportBundle:
        return DefaultExportBundle(
            code=self.code,
            label=self.label,
            tags=self.tags,
            active=self.active,
            discount=self.discount,
            feature_name=self.feature_name,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_export_bundle(code: str, label: str) -> DefaultExportBundle:
    """Starts a default export bundle in status planned."""
    return DefaultExportBundle(
        code=code,
        label=label,
        tags=[],
        active=False,
        discount=0.0,
        feature_name="",
        approved=False,
        status=DefaultExportBundleStatus.PLANNED,
    )


class DefaultExportBundleRule(Protocol):
    """A rule a default export bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportBundle) -> list[str]: ...


@dataclass
class DefaultExportBundleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultExportBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportBundleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExportBundle) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DefaultExportBundleRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultExportBundle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportBundleValidator:
    """Runs every rule of a default export bundle."""

    rules: list[DefaultExportBundleRule]

    def validate(self, item: DefaultExportBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExportBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_bundle_validator() -> DefaultExportBundleValidator:
    return DefaultExportBundleValidator(
        rules=[DefaultExportBundleLabelLengthRule(max_length=32), DefaultExportBundleDiscountRangeRule(min=3.6, max=3094.2), DefaultExportBundleRequiredFeatureNameRule(message="default export bundle needs this field")],
    )


class DefaultExportBundleStore(Protocol):
    """Keeps default export bundles by code."""

    def find(self, code: str) -> DefaultExportBundle | None: ...

    def save(self, item: DefaultExportBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportBundle]: ...


@dataclass
class MemoryDefaultExportBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportBundle]
    order: list[str]

    def find(self, code: str) -> DefaultExportBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportBundle) -> None:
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

    def list(self) -> list[DefaultExportBundle]:
        out: list[DefaultExportBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_bundle_store() -> DefaultExportBundleStore:
    return MemoryDefaultExportBundleStore(items={}, order=[])


@dataclass
class CachedDefaultExportBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportBundleStore
    entries: dict[str, DefaultExportBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportBundle]:
        return self.inner.list()


def new_cached_default_export_bundle_store(
    inner: MemoryDefaultExportBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportBundleStore:
    return CachedDefaultExportBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportBundleQuery:
    """Selects default export bundles. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportBundle]) -> list[DefaultExportBundle]:
        matched: list[DefaultExportBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_bundles(
    store: DefaultExportBundleStore,
    query: DefaultExportBundleQuery,
) -> list[DefaultExportBundle]:
    return query.apply(store.list())


class DefaultExportBundleModifier(Protocol):
    """One step of the default export bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportBundle, value: float) -> float: ...


@dataclass
class TieredDefaultExportBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExportBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultExportBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExportBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelDefaultExportBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultExportBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultExportBundleDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: DefaultExportBundle, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class DefaultExportBundleEngine:
    """Runs the default export bundle steps in order and keeps a trace of each."""

    steps: list[DefaultExportBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultExportBundle) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultExportBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_export_bundle_engine() -> DefaultExportBundleEngine:
    return DefaultExportBundleEngine(
        steps=[TieredDefaultExportBundleAdjuster(bounds=[4999.0, 5136.0, 5302.0, 7346.0], rates=[0.86, 1.03, 0.92, 1.0]), PercentDefaultExportBundleAdjuster(percent=-16.2), LabelDefaultExportBundleAdjuster(factors={"east": 1.14}), DefaultExportBundleDiscountOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=2.8,
        ceiling=95007.0,
    )


@dataclass
class DefaultExportBundleView:
    """How screens and exports show a default export bundle."""

    code: str
    label: str
    active_text: str
    discount_text: str
    feature_name: str
    approved_text: str
    status_label: str


def to_default_export_bundle_view(item: DefaultExportBundle) -> DefaultExportBundleView:
    return DefaultExportBundleView(
        code=item.code,
        label=truncate(item.label, 64),
        active_text=f"{item.active}",
        discount_text=format(item.discount, ".2f"),
        feature_name=item.feature_name,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_default_export_bundle_views(items: list[DefaultExportBundle]) -> list[DefaultExportBundleView]:
    views: list[DefaultExportBundleView] = []
    for item in items:
        views.append(to_default_export_bundle_view(item))
    return views


def sum_default_export_bundle_view(view: DefaultExportBundleView) -> float:
    parsed_discount = float(view.discount_text)
    return parsed_discount


@dataclass
class DefaultExportBundleReport:
    """Totals of default export bundles by label."""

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


def build_default_export_bundle_report(
    title: str,
    items: list[DefaultExportBundle],
    clock: Clock,
) -> DefaultExportBundleReport:
    groups: dict[str, list[DefaultExportBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultExportBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultExportBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_export_bundle(score: float) -> str:
    """Names the band a default export bundle score falls in."""
    if score < 22.8:
        return "ok"
    if score < 55.4:
        return "high"
    if score < 69.4:
        return "watch"
    return "elevated"


def default_export_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
