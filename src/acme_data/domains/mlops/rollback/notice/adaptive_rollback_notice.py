"""Adaptive rollback notices: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRollbackNoticeStatus(StrEnum):
    """Where a adaptive rollback notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveRollbackNotice:
    """A adaptive rollback notice as the rollback team keeps it."""

    code: str
    label: str
    accuracy: float
    ratio: float
    threshold: float
    model_id: str
    limit: int
    country: str
    notes: str
    status: AdaptiveRollbackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRollbackNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRollbackNoticeStatus) -> bool:
        match self.status:
            case AdaptiveRollbackNoticeStatus.CREATED:
                return next_ == AdaptiveRollbackNoticeStatus.PUBLISHED or next_ == AdaptiveRollbackNoticeStatus.RETIRED
            case AdaptiveRollbackNoticeStatus.VALIDATED:
                return next_ == AdaptiveRollbackNoticeStatus.PUBLISHED
            case AdaptiveRollbackNoticeStatus.PUBLISHED:
                match next_:
                    case AdaptiveRollbackNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRollbackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rollback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive rollback notice'} {self.code}"

    def effective_total(self) -> float:
        return round(self.ratio - self.accuracy, 2)

    def copy(self) -> AdaptiveRollbackNotice:
        return AdaptiveRollbackNotice(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            ratio=self.ratio,
            threshold=self.threshold,
            model_id=self.model_id,
            limit=self.limit,
            country=self.country,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_rollback_notice(code: str, label: str) -> AdaptiveRollbackNotice:
    """Starts a adaptive rollback notice in status created."""
    return AdaptiveRollbackNotice(
        code=code,
        label=label,
        accuracy=0.0,
        ratio=0.0,
        threshold=0.0,
        model_id="",
        limit=0,
        country="",
        notes="",
        status=AdaptiveRollbackNoticeStatus.CREATED,
    )


class AdaptiveRollbackNoticeRule(Protocol):
    """A rule a adaptive rollback notice must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRollbackNotice) -> list[str]: ...


@dataclass
class AdaptiveRollbackNoticeCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRollbackNoticeModelIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackNoticeRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRollbackNoticeRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackNoticeThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveRollbackNoticeRequiredModelIdRule:
    message: str

    def check(self, item: AdaptiveRollbackNotice) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackNoticeValidator:
    """Runs every rule of a adaptive rollback notice."""

    rules: list[AdaptiveRollbackNoticeRule]

    def validate(self, item: AdaptiveRollbackNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveRollbackNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRollbackNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rollback_notice_validator() -> AdaptiveRollbackNoticeValidator:
    return AdaptiveRollbackNoticeValidator(
        rules=[AdaptiveRollbackNoticeCodePrefixRule(prefix="X"), AdaptiveRollbackNoticeModelIdLengthRule(max_length=86400), AdaptiveRollbackNoticeRatioRangeRule(min=2.3, max=1776.5), AdaptiveRollbackNoticeRequiredCodeRule(message="adaptive rollback notice needs a value"), AdaptiveRollbackNoticeThresholdRangeRule(min=4.6, max=4254.2), AdaptiveRollbackNoticeRequiredModelIdRule(message="adaptive rollback notice needs this field")],
    )


class AdaptiveRollbackNoticeStore(Protocol):
    """Keeps adaptive rollback notices by code."""

    def find(self, code: str) -> AdaptiveRollbackNotice | None: ...

    def save(self, item: AdaptiveRollbackNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRollbackNotice]: ...


@dataclass
class MemoryAdaptiveRollbackNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRollbackNotice]
    order: list[str]

    def find(self, code: str) -> AdaptiveRollbackNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRollbackNotice) -> None:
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

    def list(self) -> list[AdaptiveRollbackNotice]:
        out: list[AdaptiveRollbackNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_rollback_notice_store() -> AdaptiveRollbackNoticeStore:
    return MemoryAdaptiveRollbackNoticeStore(items={}, order=[])


@dataclass
class CachedAdaptiveRollbackNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRollbackNoticeStore
    entries: dict[str, AdaptiveRollbackNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRollbackNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRollbackNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRollbackNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRollbackNotice]:
        return self.inner.list()


def new_cached_adaptive_rollback_notice_store(
    inner: MemoryAdaptiveRollbackNoticeStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRollbackNoticeStore:
    return CachedAdaptiveRollbackNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRollbackNoticeQuery:
    """Selects adaptive rollback notices. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRollbackNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRollbackNotice]) -> list[AdaptiveRollbackNotice]:
        matched: list[AdaptiveRollbackNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_rollback_notices(
    store: AdaptiveRollbackNoticeStore,
    query: AdaptiveRollbackNoticeQuery,
) -> list[AdaptiveRollbackNotice]:
    return query.apply(store.list())


@dataclass
class AdaptiveRollbackNoticeView:
    """How screens and exports show a adaptive rollback notice."""

    code_text: str
    label: str
    accuracy: str
    ratio: str
    threshold_text: str
    model_id: str
    limit: str
    country: str
    notes: str
    status_label: str


def to_adaptive_rollback_notice_view(item: AdaptiveRollbackNotice) -> AdaptiveRollbackNoticeView:
    return AdaptiveRollbackNoticeView(
        code_text=truncate(item.code, 120),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        ratio=format(item.ratio, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        model_id=item.model_id,
        limit=str(item.limit),
        country=truncate(item.country, 120),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rollback_notice_views(items: list[AdaptiveRollbackNotice]) -> list[AdaptiveRollbackNoticeView]:
    views: list[AdaptiveRollbackNoticeView] = []
    for item in items:
        views.append(to_adaptive_rollback_notice_view(item))
    return views


def sum_adaptive_rollback_notice_view(view: AdaptiveRollbackNoticeView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio)
    parsed_threshold = float(view.threshold_text)
    return parsed_accuracy + parsed_ratio + parsed_threshold


@dataclass
class AdaptiveRollbackNoticeReport:
    """Totals of adaptive rollback notices by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_adaptive_rollback_notice_report(
    title: str,
    items: list[AdaptiveRollbackNotice],
    clock: Clock,
) -> AdaptiveRollbackNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveRollbackNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_rollback_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89392.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89392.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_rollback_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def adaptive_rollback_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_rollback_notice_code(code: str) -> str:
    """Puts a adaptive rollback notice code in its canonical ARN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARN-"):
        return clean
    return f"ARN-{clean.replace(' ', '-')}"
