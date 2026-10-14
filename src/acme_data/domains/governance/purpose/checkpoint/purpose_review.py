"""Purpose reviews: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeReviewStatus(StrEnum):
    """Where a purpose review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeReview:
    """One purpose review, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    pinned: bool
    name: str
    schema_version: int
    locale: str
    column: str
    budget: float
    status: PurposeReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeReviewStatus) -> bool:
        match self.status:
            case PurposeReviewStatus.IDLE:
                match next_:
                    case PurposeReviewStatus.STOPPED:
                        return True
                return False
            case PurposeReviewStatus.WARMING:
                return next_ == PurposeReviewStatus.READY or next_ == PurposeReviewStatus.DRAINING
            case PurposeReviewStatus.READY:
                return next_ == PurposeReviewStatus.DRAINING or next_ == PurposeReviewStatus.STOPPED
            case PurposeReviewStatus.DRAINING:
                match next_:
                    case PurposeReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(self.budget * self.ratio, 2)

    def copy(self) -> PurposeReview:
        return PurposeReview(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            pinned=self.pinned,
            name=self.name,
            schema_version=self.schema_version,
            locale=self.locale,
            column=self.column,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_purpose_review(code: str, label: str) -> PurposeReview:
    """Starts a purpose review in status idle."""
    return PurposeReview(
        code=code,
        label=label,
        ratio=0.0,
        pinned=False,
        name="",
        schema_version=0,
        locale="",
        column="",
        budget=0.0,
        status=PurposeReviewStatus.IDLE,
    )


class PurposeReviewRule(Protocol):
    """A rule a purpose review must pass. Check returns its problems, or none."""

    def check(self, item: PurposeReview) -> list[str]: ...


@dataclass
class PurposeReviewAllowedNameRule:
    allowed: list[str]

    def check(self, item: PurposeReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class PurposeReviewLocaleLengthRule:
    max_length: int

    def check(self, item: PurposeReview) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeReviewRequiredNameRule:
    message: str

    def check(self, item: PurposeReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: PurposeReview) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeReviewCodePrefixRule:
    prefix: str

    def check(self, item: PurposeReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeReviewValidator:
    """Runs every rule of a purpose review."""

    rules: list[PurposeReviewRule]

    def validate(self, item: PurposeReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_review_validator() -> PurposeReviewValidator:
    return PurposeReviewValidator(
        rules=[PurposeReviewAllowedNameRule(allowed=["scheduled"]), PurposeReviewLocaleLengthRule(max_length=86400), PurposeReviewRequiredNameRule(message="purpose review needs a value"), PurposeReviewRatioRangeRule(min=5.7, max=3880.0), PurposeReviewCodePrefixRule(prefix="REF")],
    )


class PurposeReviewStore(Protocol):
    """Keeps purpose reviews by code."""

    def find(self, code: str) -> PurposeReview | None: ...

    def save(self, item: PurposeReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeReview]: ...


@dataclass
class MemoryPurposeReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeReview]
    order: list[str]

    def find(self, code: str) -> PurposeReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeReview) -> None:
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

    def list(self) -> list[PurposeReview]:
        out: list[PurposeReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_review_store() -> PurposeReviewStore:
    return MemoryPurposeReviewStore(items={}, order=[])


@dataclass
class CachedPurposeReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeReviewStore
    entries: dict[str, PurposeReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeReview]:
        return self.inner.list()


def new_cached_purpose_review_store(inner: MemoryPurposeReviewStore, ttl: int, clock: Clock) -> PurposeReviewStore:
    return CachedPurposeReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeReviewQuery:
    """Selects purpose reviews. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeReview]) -> list[PurposeReview]:
        matched: list[PurposeReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_reviews(store: PurposeReviewStore, query: PurposeReviewQuery) -> list[PurposeReview]:
    return query.apply(store.list())


class PurposeReviewModifier(Protocol):
    """One step of the purpose review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeReview, value: float) -> float: ...


@dataclass
class FlaggedPurposeReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPurposeReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PurposeReviewSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: PurposeReview, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumPurposeReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePurposeReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PurposeReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeReviewEngine:
    """Runs the purpose review steps in order and keeps a trace of each."""

    steps: list[PurposeReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeReview) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_review_engine(flags: Registry) -> PurposeReviewEngine:
    return PurposeReviewEngine(
        steps=[FlaggedPurposeReviewAdjuster(flags=flags, flag="purpose-review-legacy", percent=-4.3), TieredPurposeReviewAdjuster(bounds=[1503.0, 2801.0, 7269.0], rates=[0.91, 1.02, 0.86]), PurposeReviewSchemaVersionOffsetAdjuster(weight=0.09), MinimumPurposeReviewAdjuster(minimum=27.3), LocalePurposeReviewAdjuster(factors={"east": 0.96, "north": 1.09, "central": 0.79})],
        trace=[],
        floor=1.1,
        ceiling=72854.6,
    )


@dataclass
class PurposeReviewView:
    """How screens and exports show a purpose review."""

    code_text: str
    label: str
    ratio: str
    pinned: str
    name: str
    schema_version_text: str
    locale_text: str
    column_text: str
    budget: str
    status_label: str


def to_purpose_review_view(item: PurposeReview) -> PurposeReviewView:
    return PurposeReviewView(
        code_text=item.code,
        label=truncate(item.label, 80),
        ratio=format(item.ratio, ".2f"),
        pinned=f"{item.pinned}",
        name=truncate(item.name, 64),
        schema_version_text=str(item.schema_version),
        locale_text=item.locale,
        column_text=item.column,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_review_views(items: list[PurposeReview]) -> list[PurposeReviewView]:
    views: list[PurposeReviewView] = []
    for item in items:
        views.append(to_purpose_review_view(item))
    return views


def sum_purpose_review_view(view: PurposeReviewView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_schema_version = int(view.schema_version_text)
    parsed_budget = float(view.budget)
    return parsed_ratio + float(parsed_schema_version) + parsed_budget


@dataclass
class PurposeReviewReport:
    """Totals of purpose reviews by locale."""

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


def build_purpose_review_report(title: str, items: list[PurposeReview], clock: Clock) -> PurposeReviewReport:
    groups: dict[str, list[PurposeReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return PurposeReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_purpose_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_review_code(code: str) -> str:
    """Puts a purpose review code in its canonical PR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PR-"):
        return clean
    return f"PR-{clean.replace(' ', '-')}"
