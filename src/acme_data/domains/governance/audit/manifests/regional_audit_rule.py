"""Regional audit rules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalAuditRuleStatus(StrEnum):
    """Where a regional audit rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalAuditRule:
    """One regional audit rule, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    watermark: int
    timezone: str
    minimum: float
    status: RegionalAuditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAuditRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalAuditRuleStatus) -> bool:
        match self.status:
            case RegionalAuditRuleStatus.CREATED:
                return next_ == RegionalAuditRuleStatus.VALIDATED or next_ == RegionalAuditRuleStatus.RETIRED
            case RegionalAuditRuleStatus.VALIDATED:
                match next_:
                    case RegionalAuditRuleStatus.PUBLISHED | RegionalAuditRuleStatus.RETIRED:
                        return True
                return False
            case RegionalAuditRuleStatus.PUBLISHED:
                match next_:
                    case RegionalAuditRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAuditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional audit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.watermark) + float(self.freshness_hours), 2)

    def copy(self) -> RegionalAuditRule:
        return RegionalAuditRule(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            timezone=self.timezone,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_audit_rule(code: str, name: str) -> RegionalAuditRule:
    """Starts a regional audit rule in status created."""
    return RegionalAuditRule(
        code=code,
        name=name,
        freshness_hours=0,
        watermark=0,
        timezone="",
        minimum=0.0,
        status=RegionalAuditRuleStatus.CREATED,
    )


class RegionalAuditRuleRule(Protocol):
    """A rule a regional audit rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAuditRule) -> list[str]: ...


@dataclass
class RegionalAuditRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalAuditRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class RegionalAuditRuleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RegionalAuditRule) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RegionalAuditRuleRequiredTimezoneRule:
    message: str

    def check(self, item: RegionalAuditRule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAuditRuleRequiredCodeRule:
    message: str

    def check(self, item: RegionalAuditRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAuditRuleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalAuditRule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalAuditRuleTimezoneLengthRule:
    max_length: int

    def check(self, item: RegionalAuditRule) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAuditRuleValidator:
    """Runs every rule of a regional audit rule."""

    rules: list[RegionalAuditRuleRule]

    def validate(self, item: RegionalAuditRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalAuditRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAuditRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_audit_rule_validator() -> RegionalAuditRuleValidator:
    return RegionalAuditRuleValidator(
        rules=[RegionalAuditRuleAllowedCodeRule(allowed=["capped"]), RegionalAuditRuleWatermarkRangeRule(min=80, max=120), RegionalAuditRuleRequiredTimezoneRule(message="regional audit rule needs this field"), RegionalAuditRuleRequiredCodeRule(message="regional audit rule needs a value"), RegionalAuditRuleFreshnessHoursRangeRule(min=80, max=255), RegionalAuditRuleTimezoneLengthRule(max_length=16)],
    )


class RegionalAuditRuleStore(Protocol):
    """Keeps regional audit rules by code."""

    def find(self, code: str) -> RegionalAuditRule | None: ...

    def save(self, item: RegionalAuditRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAuditRule]: ...


@dataclass
class MemoryRegionalAuditRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAuditRule]
    order: list[str]

    def find(self, code: str) -> RegionalAuditRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAuditRule) -> None:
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

    def list(self) -> list[RegionalAuditRule]:
        out: list[RegionalAuditRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_audit_rule_store() -> RegionalAuditRuleStore:
    return MemoryRegionalAuditRuleStore(items={}, order=[])


@dataclass
class CachedRegionalAuditRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAuditRuleStore
    entries: dict[str, RegionalAuditRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAuditRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAuditRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAuditRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAuditRule]:
        return self.inner.list()


def new_cached_regional_audit_rule_store(
    inner: MemoryRegionalAuditRuleStore,
    ttl: int,
    clock: Clock,
) -> RegionalAuditRuleStore:
    return CachedRegionalAuditRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RegionalAuditRuleQuery:
    """Selects regional audit rules. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAuditRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAuditRule]) -> list[RegionalAuditRule]:
        matched: list[RegionalAuditRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_audit_rules(
    store: RegionalAuditRuleStore,
    query: RegionalAuditRuleQuery,
) -> list[RegionalAuditRule]:
    return query.apply(store.list())


class RegionalAuditRuleFactor(Protocol):
    """One step of the regional audit rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAuditRule, value: float) -> float: ...


@dataclass
class RoundingRegionalAuditRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAuditRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalAuditRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAuditRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalAuditRuleMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: RegionalAuditRule, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredRegionalAuditRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAuditRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalAuditRuleEngine:
    """Runs the regional audit rule steps in order and keeps a trace of each."""

    steps: list[RegionalAuditRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalAuditRule) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RegionalAuditRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_audit_rule_engine() -> RegionalAuditRuleEngine:
    return RegionalAuditRuleEngine(
        steps=[RoundingRegionalAuditRuleAdjuster(step=0.1), PercentRegionalAuditRuleAdjuster(percent=14.9), RegionalAuditRuleMinimumOffsetAdjuster(weight=0.85), TieredRegionalAuditRuleAdjuster(bounds=[1705.0, 3015.0, 3801.0, 8378.0], rates=[0.99, 1.19, 1.19, 1.04])],
        trace=[],
        floor=0.8,
        ceiling=8367.4,
    )


@dataclass
class RegionalAuditRuleView:
    """How screens and exports show a regional audit rule."""

    code: str
    name: str
    freshness_hours: str
    watermark: str
    timezone: str
    minimum: str
    status_label: str


def to_regional_audit_rule_view(item: RegionalAuditRule) -> RegionalAuditRuleView:
    return RegionalAuditRuleView(
        code=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        watermark=str(item.watermark),
        timezone=truncate(item.timezone, 80),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_audit_rule_views(items: list[RegionalAuditRule]) -> list[RegionalAuditRuleView]:
    views: list[RegionalAuditRuleView] = []
    for item in items:
        views.append(to_regional_audit_rule_view(item))
    return views


def sum_regional_audit_rule_view(view: RegionalAuditRuleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_watermark = int(view.watermark)
    parsed_minimum = float(view.minimum)
    return float(parsed_freshness_hours) + float(parsed_watermark) + parsed_minimum


@dataclass
class RegionalAuditRuleReport:
    """Totals of regional audit rules by name."""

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


def build_regional_audit_rule_report(
    title: str,
    items: list[RegionalAuditRule],
    clock: Clock,
) -> RegionalAuditRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalAuditRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalAuditRuleCoordinator:
    """Moves regional audit rules through their life cycle and keeps a journal of what it did."""

    store: RegionalAuditRuleStore
    validator: RegionalAuditRuleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalAuditRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional audit rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalAuditRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional audit rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalAuditRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional audit rule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_audit_rule_coordinator(
    store: RegionalAuditRuleStore,
    clock: Clock,
) -> RegionalAuditRuleCoordinator:
    return RegionalAuditRuleCoordinator(
        store=store,
        validator=default_regional_audit_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_audit_rule_engine(),
    )


def probe_regional_audit_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-audit-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_audit_rule(score: float) -> str:
    """Names the band a regional audit rule score falls in."""
    if score < 68.5:
        return "high"
    if score < 88.4:
        return "critical"
    if score < 92.0:
        return "minimal"
    return "watch"
