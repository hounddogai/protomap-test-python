"""Join path estimates: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathEstimateStatus(StrEnum):
    """Where a join path estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathEstimate:
    """A join path estimate. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    locale: str
    accuracy: float
    budget: float
    rate: float
    status: JoinPathEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathEstimateStatus) -> bool:
        match self.status:
            case JoinPathEstimateStatus.PROPOSED:
                return next_ == JoinPathEstimateStatus.APPROVED or next_ == JoinPathEstimateStatus.REJECTED
            case JoinPathEstimateStatus.APPROVED:
                return next_ == JoinPathEstimateStatus.REJECTED
            case JoinPathEstimateStatus.REJECTED:
                return next_ == JoinPathEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: JoinPathEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.rate - self.accuracy, 2)

    def copy(self) -> JoinPathEstimate:
        return JoinPathEstimate(
            code=self.code,
            title=self.title,
            channel=self.channel,
            locale=self.locale,
            accuracy=self.accuracy,
            budget=self.budget,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_join_path_estimate(code: str, title: str) -> JoinPathEstimate:
    """Starts a join path estimate in status proposed."""
    return JoinPathEstimate(
        code=code,
        title=title,
        channel="",
        locale="",
        accuracy=0.0,
        budget=0.0,
        rate=0.0,
        status=JoinPathEstimateStatus.PROPOSED,
    )


class JoinPathEstimateRule(Protocol):
    """A rule a join path estimate must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathEstimate) -> list[str]: ...


@dataclass
class JoinPathEstimateRequiredCodeRule:
    message: str

    def check(self, item: JoinPathEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathEstimateCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathEstimateRequiredChannelRule:
    message: str

    def check(self, item: JoinPathEstimate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathEstimateRateRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathEstimate) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathEstimateValidator:
    """Runs every rule of a join path estimate."""

    rules: list[JoinPathEstimateRule]

    def validate(self, item: JoinPathEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_estimate_validator() -> JoinPathEstimateValidator:
    return JoinPathEstimateValidator(
        rules=[JoinPathEstimateRequiredCodeRule(message="join path estimate needs a value"), JoinPathEstimateCodeLengthRule(max_length=32), JoinPathEstimateRequiredChannelRule(message="join path estimate needs an entry"), JoinPathEstimateRateRangeRule(min=7.2, max=4865.9)],
    )


class JoinPathEstimateStore(Protocol):
    """Keeps join path estimates by code."""

    def find(self, code: str) -> JoinPathEstimate | None: ...

    def save(self, item: JoinPathEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathEstimate]: ...


@dataclass
class MemoryJoinPathEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathEstimate]
    order: list[str]

    def find(self, code: str) -> JoinPathEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathEstimate) -> None:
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

    def list(self) -> list[JoinPathEstimate]:
        out: list[JoinPathEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_estimate_store() -> JoinPathEstimateStore:
    return MemoryJoinPathEstimateStore(items={}, order=[])


@dataclass
class CachedJoinPathEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathEstimateStore
    entries: dict[str, JoinPathEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathEstimate]:
        return self.inner.list()


def new_cached_join_path_estimate_store(
    inner: MemoryJoinPathEstimateStore,
    ttl: int,
    clock: Clock,
) -> JoinPathEstimateStore:
    return CachedJoinPathEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathEstimateQuery:
    """Selects join path estimates. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathEstimate]) -> list[JoinPathEstimate]:
        matched: list[JoinPathEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_estimates(store: JoinPathEstimateStore, query: JoinPathEstimateQuery) -> list[JoinPathEstimate]:
    return query.apply(store.list())


class JoinPathEstimateStep(Protocol):
    """One step of the join path estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathEstimate, value: float) -> float: ...


@dataclass
class TieredJoinPathEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelJoinPathEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: JoinPathEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapJoinPathEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathEstimateBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: JoinPathEstimate, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class JoinPathEstimateEngine:
    """Runs the join path estimate steps in order and keeps a trace of each."""

    steps: list[JoinPathEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathEstimate) -> float:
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

    def evaluate_all(self, items: list[JoinPathEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_estimate_engine() -> JoinPathEstimateEngine:
    return JoinPathEstimateEngine(
        steps=[TieredJoinPathEstimateAdjuster(bounds=[4228.0, 7631.0], rates=[1.0, 1.06]), ChannelJoinPathEstimateAdjuster(factors={"north": 1.01, "south": 1.32, "east": 1.0}), CapJoinPathEstimateAdjuster(cap=29201.0), JoinPathEstimateBudgetOffsetAdjuster(weight=0.63)],
        trace=[],
        floor=0.7,
        ceiling=4497.4,
    )


@dataclass
class JoinPathEstimateView:
    """How screens and exports show a join path estimate."""

    code_text: str
    title: str
    channel: str
    locale: str
    accuracy: str
    budget_text: str
    rate_text: str
    status_label: str


def to_join_path_estimate_view(item: JoinPathEstimate) -> JoinPathEstimateView:
    return JoinPathEstimateView(
        code_text=item.code,
        title=item.title,
        channel=truncate(item.channel, 64),
        locale=item.locale,
        accuracy=format(item.accuracy, ".2f"),
        budget_text=format(item.budget, ".2f"),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_estimate_views(items: list[JoinPathEstimate]) -> list[JoinPathEstimateView]:
    views: list[JoinPathEstimateView] = []
    for item in items:
        views.append(to_join_path_estimate_view(item))
    return views


def sum_join_path_estimate_view(view: JoinPathEstimateView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget_text)
    parsed_rate = float(view.rate_text)
    return parsed_accuracy + parsed_budget + parsed_rate


@dataclass
class JoinPathEstimateReport:
    """Totals of join path estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_join_path_estimate_report(
    title: str,
    items: list[JoinPathEstimate],
    clock: Clock,
) -> JoinPathEstimateReport:
    groups: dict[str, list[JoinPathEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return JoinPathEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathEstimateWorkflow:
    """Moves join path estimates through their life cycle and keeps a journal of what it did."""

    store: JoinPathEstimateStore
    validator: JoinPathEstimateValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_join_path_estimate_workflow(store: JoinPathEstimateStore, clock: Clock) -> JoinPathEstimateWorkflow:
    return JoinPathEstimateWorkflow(
        store=store,
        validator=default_join_path_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_estimate_engine(),
    )


def probe_join_path_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def join_path_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_join_path_estimate_code(code: str) -> str:
    """Puts a join path estimate code in its canonical JPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPE-"):
        return clean
    return f"JPE-{clean.replace(' ', '-')}"
