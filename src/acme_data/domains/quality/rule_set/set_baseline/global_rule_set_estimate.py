"""Global rule set estimates: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_estimate.capped_incident_milestone import (
    classify_capped_incident_milestone,
)
from acme_data.domains.quality.incident.incident_estimate.default_incident_policy import DefaultIncidentPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalRuleSetEstimateStatus(StrEnum):
    """Where a global rule set estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalRuleSetEstimate:
    """A global rule set estimate as the rule set team keeps it."""

    code: str
    label: str
    timezone: str
    attempts: int
    country: str
    region: str
    status: GlobalRuleSetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetEstimateStatus) -> bool:
        match self.status:
            case GlobalRuleSetEstimateStatus.NEW:
                match next_:
                    case GlobalRuleSetEstimateStatus.QUEUED | GlobalRuleSetEstimateStatus.DONE:
                        return True
                return False
            case GlobalRuleSetEstimateStatus.QUEUED:
                return next_ == GlobalRuleSetEstimateStatus.RUNNING or next_ == GlobalRuleSetEstimateStatus.DONE
            case GlobalRuleSetEstimateStatus.RUNNING:
                match next_:
                    case GlobalRuleSetEstimateStatus.DONE | GlobalRuleSetEstimateStatus.FAILED:
                        return True
                return False
            case GlobalRuleSetEstimateStatus.DONE:
                return next_ == GlobalRuleSetEstimateStatus.FAILED
        return False

    def move_to(self, next_: GlobalRuleSetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global rule set estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> GlobalRuleSetEstimate:
        return GlobalRuleSetEstimate(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            attempts=self.attempts,
            country=self.country,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_rule_set_estimate(code: str, label: str) -> GlobalRuleSetEstimate:
    """Starts a global rule set estimate in status new."""
    return GlobalRuleSetEstimate(
        code=code,
        label=label,
        timezone="",
        attempts=0,
        country="",
        region="",
        status=GlobalRuleSetEstimateStatus.NEW,
    )


class GlobalRuleSetEstimateRule(Protocol):
    """A rule a global rule set estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetEstimate) -> list[str]: ...


@dataclass
class GlobalRuleSetEstimateRequiredCountryRule:
    message: str

    def check(self, item: GlobalRuleSetEstimate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetEstimateTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetEstimate) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetEstimateCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRuleSetEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRuleSetEstimateValidator:
    """Runs every rule of a global rule set estimate."""

    rules: list[GlobalRuleSetEstimateRule]

    def validate(self, item: GlobalRuleSetEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRuleSetEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_estimate_validator() -> GlobalRuleSetEstimateValidator:
    return GlobalRuleSetEstimateValidator(
        rules=[GlobalRuleSetEstimateRequiredCountryRule(message="global rule set estimate needs an entry"), GlobalRuleSetEstimateTimezoneLengthRule(max_length=16), GlobalRuleSetEstimateCodePrefixRule(prefix="ACM")],
    )


class GlobalRuleSetEstimateStore(Protocol):
    """Keeps global rule set estimates by code."""

    def find(self, code: str) -> GlobalRuleSetEstimate | None: ...

    def save(self, item: GlobalRuleSetEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetEstimate]: ...


@dataclass
class MemoryGlobalRuleSetEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetEstimate) -> None:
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

    def list(self) -> list[GlobalRuleSetEstimate]:
        out: list[GlobalRuleSetEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_estimate_store() -> GlobalRuleSetEstimateStore:
    return MemoryGlobalRuleSetEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetEstimateStore
    entries: dict[str, GlobalRuleSetEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetEstimate]:
        return self.inner.list()


def new_cached_global_rule_set_estimate_store(
    inner: MemoryGlobalRuleSetEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetEstimateStore:
    return CachedGlobalRuleSetEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetEstimateQuery:
    """Selects global rule set estimates. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetEstimate]) -> list[GlobalRuleSetEstimate]:
        matched: list[GlobalRuleSetEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_estimates(
    store: GlobalRuleSetEstimateStore,
    query: GlobalRuleSetEstimateQuery,
) -> list[GlobalRuleSetEstimate]:
    return query.apply(store.list())


class GlobalRuleSetEstimateModifier(Protocol):
    """One step of the global rule set estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetEstimate, value: float) -> float: ...


@dataclass
class GlobalRuleSetEstimateAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: GlobalRuleSetEstimate, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedGlobalRuleSetEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRuleSetEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalRuleSetEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRuleSetEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalRuleSetEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRuleSetEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalRuleSetEstimateEngine:
    """Runs the global rule set estimate steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalRuleSetEstimate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_rule_set_estimate_engine(flags: Registry) -> GlobalRuleSetEstimateEngine:
    return GlobalRuleSetEstimateEngine(
        steps=[GlobalRuleSetEstimateAttemptsOffsetAdjuster(weight=1.88), FlaggedGlobalRuleSetEstimateAdjuster(flags=flags, flag="global-rule-set-estimate-lenient", percent=-3.5), RoundingGlobalRuleSetEstimateAdjuster(step=0.25), MinimumGlobalRuleSetEstimateAdjuster(minimum=18.0)],
        trace=[],
        floor=2.3,
        ceiling=18853.6,
    )


@dataclass
class GlobalRuleSetEstimateView:
    """How screens and exports show a global rule set estimate."""

    code: str
    label_text: str
    timezone: str
    attempts_text: str
    country: str
    region_text: str
    status_label: str


def to_global_rule_set_estimate_view(item: GlobalRuleSetEstimate) -> GlobalRuleSetEstimateView:
    return GlobalRuleSetEstimateView(
        code=item.code,
        label_text=item.label,
        timezone=truncate(item.timezone, 80),
        attempts_text=str(item.attempts),
        country=truncate(item.country, 40),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_global_rule_set_estimate_views(items: list[GlobalRuleSetEstimate]) -> list[GlobalRuleSetEstimateView]:
    views: list[GlobalRuleSetEstimateView] = []
    for item in items:
        views.append(to_global_rule_set_estimate_view(item))
    return views


def sum_global_rule_set_estimate_view(view: GlobalRuleSetEstimateView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


@dataclass
class GlobalRuleSetEstimateReport:
    """Totals of global rule set estimates by country."""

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


def build_global_rule_set_estimate_report(
    title: str,
    items: list[GlobalRuleSetEstimate],
    clock: Clock,
) -> GlobalRuleSetEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalRuleSetEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalRuleSetEstimateCoordinator:
    """Moves global rule set estimates through their life cycle and keeps a journal of what it did."""

    store: GlobalRuleSetEstimateStore
    validator: GlobalRuleSetEstimateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRuleSetEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRuleSetEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRuleSetEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set estimate {code} not found")
        result = self.engine.evaluate(item)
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


def new_global_rule_set_estimate_coordinator(
    store: GlobalRuleSetEstimateStore,
    clock: Clock,
    flags: Registry,
) -> GlobalRuleSetEstimateCoordinator:
    return GlobalRuleSetEstimateCoordinator(
        store=store,
        validator=default_global_rule_set_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rule_set_estimate_engine(flags),
    )


def global_rule_set_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_global_rule_set_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-rule-set-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_global_rule_set_estimate(score: float) -> str:
    """Names the band a global rule set estimate score falls in."""
    if score < 29.1:
        return "elevated"
    if score < 42.9:
        return "minimal"
    return "watch"


def summarize_default_incident_policies_for_estimate(items: list[DefaultIncidentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_global_rule_set_estimates_from_policy(items: list[DefaultIncidentPolicy]) -> list[GlobalRuleSetEstimate]:
    out: list[GlobalRuleSetEstimate] = []
    for item in items:
        derived = new_global_rule_set_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_global_rule_set_estimate(item: GlobalRuleSetEstimate) -> str:
    return classify_capped_incident_milestone(item.measured_value())
