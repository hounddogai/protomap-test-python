"""Idle cluster summaries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterSummaryStatus(StrEnum):
    """Where a idle cluster summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IdleClusterSummary:
    """The record of a idle cluster summary and its current status."""

    code: str
    name: str
    score: float
    retries: int
    contact_email: str
    status: IdleClusterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IdleClusterSummaryStatus) -> bool:
        match self.status:
            case IdleClusterSummaryStatus.PROPOSED:
                match next_:
                    case IdleClusterSummaryStatus.WITHDRAWN:
                        return True
                return False
            case IdleClusterSummaryStatus.APPROVED:
                match next_:
                    case IdleClusterSummaryStatus.WITHDRAWN:
                        return True
                return False
            case IdleClusterSummaryStatus.REJECTED:
                match next_:
                    case IdleClusterSummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(self.score + float(self.retries), 2)

    def copy(self) -> IdleClusterSummary:
        return IdleClusterSummary(
            code=self.code,
            name=self.name,
            score=self.score,
            retries=self.retries,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_idle_cluster_summary(code: str, name: str) -> IdleClusterSummary:
    """Starts a idle cluster summary in status proposed."""
    return IdleClusterSummary(
        code=code,
        name=name,
        score=0.0,
        retries=0,
        contact_email="",
        status=IdleClusterSummaryStatus.PROPOSED,
    )


class IdleClusterSummaryRule(Protocol):
    """A rule a idle cluster summary must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterSummary) -> list[str]: ...


@dataclass
class IdleClusterSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterSummaryCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterSummaryRequiredNameRule:
    message: str

    def check(self, item: IdleClusterSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterSummaryRequiredContactEmailRule:
    message: str

    def check(self, item: IdleClusterSummary) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterSummaryValidator:
    """Runs every rule of a idle cluster summary."""

    rules: list[IdleClusterSummaryRule]

    def validate(self, item: IdleClusterSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_summary_validator() -> IdleClusterSummaryValidator:
    return IdleClusterSummaryValidator(
        rules=[IdleClusterSummaryRetriesRangeRule(min=86400, max=86400), IdleClusterSummaryCodeLengthRule(max_length=80), IdleClusterSummaryRequiredNameRule(message="idle cluster summary needs an entry"), IdleClusterSummaryRequiredContactEmailRule(message="idle cluster summary needs an entry")],
    )


class IdleClusterSummaryStore(Protocol):
    """Keeps idle cluster summaries by code."""

    def find(self, code: str) -> IdleClusterSummary | None: ...

    def save(self, item: IdleClusterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterSummary]: ...


@dataclass
class MemoryIdleClusterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterSummary]
    order: list[str]

    def find(self, code: str) -> IdleClusterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterSummary) -> None:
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

    def list(self) -> list[IdleClusterSummary]:
        out: list[IdleClusterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_summary_store() -> IdleClusterSummaryStore:
    return MemoryIdleClusterSummaryStore(items={}, order=[])


@dataclass
class CachedIdleClusterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterSummaryStore
    entries: dict[str, IdleClusterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterSummary]:
        return self.inner.list()


def new_cached_idle_cluster_summary_store(
    inner: MemoryIdleClusterSummaryStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterSummaryStore:
    return CachedIdleClusterSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterSummaryQuery:
    """Selects idle cluster summaries. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterSummary]) -> list[IdleClusterSummary]:
        matched: list[IdleClusterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_summaries(
    store: IdleClusterSummaryStore,
    query: IdleClusterSummaryQuery,
) -> list[IdleClusterSummary]:
    return query.apply(store.list())


class IdleClusterSummaryModifier(Protocol):
    """One step of the idle cluster summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterSummary, value: float) -> float: ...


@dataclass
class MinimumIdleClusterSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingIdleClusterSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentIdleClusterSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterSummaryScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: IdleClusterSummary, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class IdleClusterSummaryEngine:
    """Runs the idle cluster summary steps in order and keeps a trace of each."""

    steps: list[IdleClusterSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterSummary) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[IdleClusterSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_summary_engine() -> IdleClusterSummaryEngine:
    return IdleClusterSummaryEngine(
        steps=[MinimumIdleClusterSummaryAdjuster(minimum=27.7), RoundingIdleClusterSummaryAdjuster(step=1.0), PercentIdleClusterSummaryAdjuster(percent=18.9), TieredIdleClusterSummaryAdjuster(bounds=[1194.0, 7932.0, 8290.0, 9411.0], rates=[0.87, 0.91, 1.17, 1.01]), IdleClusterSummaryScoreOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=3.3,
        ceiling=67030.7,
    )


@dataclass
class IdleClusterSummaryView:
    """How screens and exports show a idle cluster summary."""

    code: str
    name: str
    score_text: str
    retries_text: str
    contact_email: str
    status_label: str


def to_idle_cluster_summary_view(item: IdleClusterSummary) -> IdleClusterSummaryView:
    return IdleClusterSummaryView(
        code=item.code,
        name=item.name,
        score_text=format(item.score, ".2f"),
        retries_text=str(item.retries),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_summary_views(items: list[IdleClusterSummary]) -> list[IdleClusterSummaryView]:
    views: list[IdleClusterSummaryView] = []
    for item in items:
        views.append(to_idle_cluster_summary_view(item))
    return views


def sum_idle_cluster_summary_view(view: IdleClusterSummaryView) -> float:
    parsed_score = float(view.score_text)
    parsed_retries = int(view.retries_text)
    return parsed_score + float(parsed_retries)


@dataclass
class IdleClusterSummaryReport:
    """Totals of idle cluster summaries by name."""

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


def build_idle_cluster_summary_report(
    title: str,
    items: list[IdleClusterSummary],
    clock: Clock,
) -> IdleClusterSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterSummaryService:
    """Moves idle cluster summaries through their life cycle and keeps a journal of what it did."""

    store: IdleClusterSummaryStore
    validator: IdleClusterSummaryValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterSummaryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterSummaryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster summary {code} not found")
        result = self.engine.run(item)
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


def new_idle_cluster_summary_service(store: IdleClusterSummaryStore, clock: Clock) -> IdleClusterSummaryService:
    return IdleClusterSummaryService(
        store=store,
        validator=default_idle_cluster_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_summary_engine(),
    )


def idle_cluster_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def idle_cluster_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
