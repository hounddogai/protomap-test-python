"""Regional notebook summaries: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalNotebookSummaryStatus(StrEnum):
    """Where a regional notebook summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalNotebookSummary:
    """The record of a regional notebook summary and its current status."""

    code: str
    title: str
    quantity: int
    ratio: float
    currency: str
    status: RegionalNotebookSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalNotebookSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalNotebookSummaryStatus) -> bool:
        match self.status:
            case RegionalNotebookSummaryStatus.OPEN:
                return next_ == RegionalNotebookSummaryStatus.REOPENED
            case RegionalNotebookSummaryStatus.IN_REVIEW:
                return next_ == RegionalNotebookSummaryStatus.RESOLVED or next_ == RegionalNotebookSummaryStatus.REOPENED
            case RegionalNotebookSummaryStatus.RESOLVED:
                match next_:
                    case RegionalNotebookSummaryStatus.REOPENED | RegionalNotebookSummaryStatus.ARCHIVED:
                        return True
                return False
            case RegionalNotebookSummaryStatus.REOPENED:
                match next_:
                    case RegionalNotebookSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalNotebookSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional notebook summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional notebook summary'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.quantity) - self.ratio, 2)

    def copy(self) -> RegionalNotebookSummary:
        return RegionalNotebookSummary(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            ratio=self.ratio,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_notebook_summary(code: str, title: str) -> RegionalNotebookSummary:
    """Starts a regional notebook summary in status open."""
    return RegionalNotebookSummary(
        code=code,
        title=title,
        quantity=0,
        ratio=0.0,
        currency="",
        status=RegionalNotebookSummaryStatus.OPEN,
    )


class RegionalNotebookSummaryRule(Protocol):
    """A rule a regional notebook summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalNotebookSummary) -> list[str]: ...


@dataclass
class RegionalNotebookSummaryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalNotebookSummary) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RegionalNotebookSummaryRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalNotebookSummary) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalNotebookSummaryTitleLengthRule:
    max_length: int

    def check(self, item: RegionalNotebookSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalNotebookSummaryAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: RegionalNotebookSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is out of range"]
        return []


@dataclass
class RegionalNotebookSummaryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalNotebookSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalNotebookSummaryValidator:
    """Runs every rule of a regional notebook summary."""

    rules: list[RegionalNotebookSummaryRule]

    def validate(self, item: RegionalNotebookSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalNotebookSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalNotebookSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_notebook_summary_validator() -> RegionalNotebookSummaryValidator:
    return RegionalNotebookSummaryValidator(
        rules=[RegionalNotebookSummaryQuantityRangeRule(min=32, max=80), RegionalNotebookSummaryRatioRangeRule(min=6.9, max=1745.8), RegionalNotebookSummaryTitleLengthRule(max_length=16), RegionalNotebookSummaryAllowedCurrencyRule(allowed=["capped", "seasonal", "fallback"]), RegionalNotebookSummaryCodeLengthRule(max_length=255)],
    )


class RegionalNotebookSummaryStore(Protocol):
    """Keeps regional notebook summaries by code."""

    def find(self, code: str) -> RegionalNotebookSummary | None: ...

    def save(self, item: RegionalNotebookSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalNotebookSummary]: ...


@dataclass
class MemoryRegionalNotebookSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalNotebookSummary]
    order: list[str]

    def find(self, code: str) -> RegionalNotebookSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalNotebookSummary) -> None:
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

    def list(self) -> list[RegionalNotebookSummary]:
        out: list[RegionalNotebookSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_notebook_summary_store() -> RegionalNotebookSummaryStore:
    return MemoryRegionalNotebookSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalNotebookSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalNotebookSummaryStore
    entries: dict[str, RegionalNotebookSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalNotebookSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalNotebookSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalNotebookSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalNotebookSummary]:
        return self.inner.list()


def new_cached_regional_notebook_summary_store(
    inner: MemoryRegionalNotebookSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalNotebookSummaryStore:
    return CachedRegionalNotebookSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalNotebookSummaryQuery:
    """Selects regional notebook summaries. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalNotebookSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalNotebookSummary]) -> list[RegionalNotebookSummary]:
        matched: list[RegionalNotebookSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_notebook_summaries(
    store: RegionalNotebookSummaryStore,
    query: RegionalNotebookSummaryQuery,
) -> list[RegionalNotebookSummary]:
    return query.apply(store.list())


class RegionalNotebookSummaryAdjuster(Protocol):
    """One step of the regional notebook summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalNotebookSummary, value: float) -> float: ...


@dataclass
class TitleRegionalNotebookSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalNotebookSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalNotebookSummaryQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RegionalNotebookSummary, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapRegionalNotebookSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalNotebookSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalNotebookSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalNotebookSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalNotebookSummaryEngine:
    """Runs the regional notebook summary steps in order and keeps a trace of each."""

    steps: list[RegionalNotebookSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalNotebookSummary) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalNotebookSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_notebook_summary_engine() -> RegionalNotebookSummaryEngine:
    return RegionalNotebookSummaryEngine(
        steps=[TitleRegionalNotebookSummaryAdjuster(factors={"online": 0.88, "south": 1.16}), RegionalNotebookSummaryQuantityOffsetAdjuster(weight=0.54), CapRegionalNotebookSummaryAdjuster(cap=26949.0), TieredRegionalNotebookSummaryAdjuster(bounds=[3311.0, 8824.0, 9398.0], rates=[1.2, 0.97, 0.97])],
        trace=[],
        floor=2.3,
        ceiling=34752.3,
    )


@dataclass
class RegionalNotebookSummaryView:
    """How screens and exports show a regional notebook summary."""

    code: str
    title: str
    quantity_text: str
    ratio_text: str
    currency_text: str
    status_label: str


def to_regional_notebook_summary_view(item: RegionalNotebookSummary) -> RegionalNotebookSummaryView:
    return RegionalNotebookSummaryView(
        code=item.code,
        title=truncate(item.title, 120),
        quantity_text=str(item.quantity),
        ratio_text=format(item.ratio, ".2f"),
        currency_text=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_regional_notebook_summary_views(items: list[RegionalNotebookSummary]) -> list[RegionalNotebookSummaryView]:
    views: list[RegionalNotebookSummaryView] = []
    for item in items:
        views.append(to_regional_notebook_summary_view(item))
    return views


def sum_regional_notebook_summary_view(view: RegionalNotebookSummaryView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_quantity) + parsed_ratio


@dataclass
class RegionalNotebookSummaryDesk:
    """Moves regional notebook summaries through their life cycle and keeps a journal of what it did."""

    store: RegionalNotebookSummaryStore
    validator: RegionalNotebookSummaryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalNotebookSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional notebook summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalNotebookSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional notebook summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalNotebookSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional notebook summary {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_regional_notebook_summary_desk(
    store: RegionalNotebookSummaryStore,
    clock: Clock,
) -> RegionalNotebookSummaryDesk:
    return RegionalNotebookSummaryDesk(
        store=store,
        validator=default_regional_notebook_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_notebook_summary_engine(),
    )


def probe_regional_notebook_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-notebook-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_notebook_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_regional_notebook_summary(score: float) -> str:
    """Names the band a regional notebook summary score falls in."""
    if score < 32.9:
        return "low"
    if score < 41.4:
        return "critical"
    if score < 92.7:
        return "medium"
    return "high"
