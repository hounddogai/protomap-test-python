"""Strict warehouse credit rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictWarehouseCreditRuleStatus(StrEnum):
    """Where a strict warehouse credit rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictWarehouseCreditRule:
    """One strict warehouse credit rule, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    contact_email: str
    window_days: int
    source: str
    category: str
    status: StrictWarehouseCreditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictWarehouseCreditRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictWarehouseCreditRuleStatus) -> bool:
        match self.status:
            case StrictWarehouseCreditRuleStatus.NEW:
                return next_ == StrictWarehouseCreditRuleStatus.QUEUED
            case StrictWarehouseCreditRuleStatus.QUEUED:
                return next_ == StrictWarehouseCreditRuleStatus.RUNNING or next_ == StrictWarehouseCreditRuleStatus.FAILED
            case StrictWarehouseCreditRuleStatus.RUNNING:
                return next_ == StrictWarehouseCreditRuleStatus.FAILED
            case StrictWarehouseCreditRuleStatus.DONE:
                match next_:
                    case StrictWarehouseCreditRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictWarehouseCreditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict warehouse credit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.watermark) * float(self.window_days), 2)

    def copy(self) -> StrictWarehouseCreditRule:
        return StrictWarehouseCreditRule(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            contact_email=self.contact_email,
            window_days=self.window_days,
            source=self.source,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_warehouse_credit_rule(code: str, title: str) -> StrictWarehouseCreditRule:
    """Starts a strict warehouse credit rule in status new."""
    return StrictWarehouseCreditRule(
        code=code,
        title=title,
        watermark=0,
        contact_email="",
        window_days=0,
        source="",
        category="",
        status=StrictWarehouseCreditRuleStatus.NEW,
    )


class StrictWarehouseCreditRuleRule(Protocol):
    """A rule a strict warehouse credit rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictWarehouseCreditRule) -> list[str]: ...


@dataclass
class StrictWarehouseCreditRuleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditRule) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictWarehouseCreditRuleCodeLengthRule:
    max_length: int

    def check(self, item: StrictWarehouseCreditRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictWarehouseCreditRuleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictWarehouseCreditRule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictWarehouseCreditRuleValidator:
    """Runs every rule of a strict warehouse credit rule."""

    rules: list[StrictWarehouseCreditRuleRule]

    def validate(self, item: StrictWarehouseCreditRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictWarehouseCreditRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictWarehouseCreditRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_warehouse_credit_rule_validator() -> StrictWarehouseCreditRuleValidator:
    return StrictWarehouseCreditRuleValidator(
        rules=[StrictWarehouseCreditRuleWatermarkRangeRule(min=64, max=80), StrictWarehouseCreditRuleCodeLengthRule(max_length=64), StrictWarehouseCreditRuleWindowDaysRangeRule(min=120, max=120)],
    )


class StrictWarehouseCreditRuleStore(Protocol):
    """Keeps strict warehouse credit rules by code."""

    def find(self, code: str) -> StrictWarehouseCreditRule | None: ...

    def save(self, item: StrictWarehouseCreditRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictWarehouseCreditRule]: ...


@dataclass
class MemoryStrictWarehouseCreditRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictWarehouseCreditRule]
    order: list[str]

    def find(self, code: str) -> StrictWarehouseCreditRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictWarehouseCreditRule) -> None:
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

    def list(self) -> list[StrictWarehouseCreditRule]:
        out: list[StrictWarehouseCreditRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_warehouse_credit_rule_store() -> StrictWarehouseCreditRuleStore:
    return MemoryStrictWarehouseCreditRuleStore(items={}, order=[])


@dataclass
class CachedStrictWarehouseCreditRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictWarehouseCreditRuleStore
    entries: dict[str, StrictWarehouseCreditRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictWarehouseCreditRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictWarehouseCreditRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictWarehouseCreditRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictWarehouseCreditRule]:
        return self.inner.list()


def new_cached_strict_warehouse_credit_rule_store(
    inner: MemoryStrictWarehouseCreditRuleStore,
    ttl: int,
    clock: Clock,
) -> StrictWarehouseCreditRuleStore:
    return CachedStrictWarehouseCreditRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictWarehouseCreditRuleQuery:
    """Selects strict warehouse credit rules. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictWarehouseCreditRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictWarehouseCreditRule]) -> list[StrictWarehouseCreditRule]:
        matched: list[StrictWarehouseCreditRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_warehouse_credit_rules(
    store: StrictWarehouseCreditRuleStore,
    query: StrictWarehouseCreditRuleQuery,
) -> list[StrictWarehouseCreditRule]:
    return query.apply(store.list())


class StrictWarehouseCreditRuleFactor(Protocol):
    """One step of the strict warehouse credit rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float: ...


@dataclass
class StrictWarehouseCreditRuleWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentStrictWarehouseCreditRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictWarehouseCreditRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictWarehouseCreditRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictWarehouseCreditRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictWarehouseCreditRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictWarehouseCreditRuleEngine:
    """Runs the strict warehouse credit rule steps in order and keeps a trace of each."""

    steps: list[StrictWarehouseCreditRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictWarehouseCreditRule) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[StrictWarehouseCreditRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_warehouse_credit_rule_engine(flags: Registry) -> StrictWarehouseCreditRuleEngine:
    return StrictWarehouseCreditRuleEngine(
        steps=[StrictWarehouseCreditRuleWatermarkOffsetAdjuster(weight=1.57), PercentStrictWarehouseCreditRuleAdjuster(percent=-13.9), FlaggedStrictWarehouseCreditRuleAdjuster(flags=flags, flag="strict-warehouse-credit-rule-scheduled", percent=-6.8), RoundingStrictWarehouseCreditRuleAdjuster(step=0.25), TieredStrictWarehouseCreditRuleAdjuster(bounds=[881.0, 5951.0, 6228.0], rates=[1.1, 1.01, 0.87])],
        trace=[],
        floor=1.0,
        ceiling=43519.4,
    )


@dataclass
class StrictWarehouseCreditRuleView:
    """How screens and exports show a strict warehouse credit rule."""

    code: str
    title: str
    watermark: str
    contact_email_text: str
    window_days_text: str
    source: str
    category: str
    status_label: str


def to_strict_warehouse_credit_rule_view(item: StrictWarehouseCreditRule) -> StrictWarehouseCreditRuleView:
    return StrictWarehouseCreditRuleView(
        code=item.code,
        title=item.title,
        watermark=str(item.watermark),
        contact_email_text=truncate(item.contact_email, 80),
        window_days_text=str(item.window_days),
        source=item.source,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_strict_warehouse_credit_rule_views(
    items: list[StrictWarehouseCreditRule],
) -> list[StrictWarehouseCreditRuleView]:
    views: list[StrictWarehouseCreditRuleView] = []
    for item in items:
        views.append(to_strict_warehouse_credit_rule_view(item))
    return views


def sum_strict_warehouse_credit_rule_view(view: StrictWarehouseCreditRuleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_watermark) + float(parsed_window_days)


@dataclass
class StrictWarehouseCreditRuleReport:
    """Totals of strict warehouse credit rules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_strict_warehouse_credit_rule_report(
    title: str,
    items: list[StrictWarehouseCreditRule],
    clock: Clock,
) -> StrictWarehouseCreditRuleReport:
    groups: dict[str, list[StrictWarehouseCreditRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictWarehouseCreditRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return StrictWarehouseCreditRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictWarehouseCreditRuleManager:
    """Moves strict warehouse credit rules through their life cycle and keeps a journal of what it did."""

    store: StrictWarehouseCreditRuleStore
    validator: StrictWarehouseCreditRuleValidator
    clock: Clock
    journal: list[str]
    engine: StrictWarehouseCreditRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictWarehouseCreditRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictWarehouseCreditRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict warehouse credit rule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_strict_warehouse_credit_rule_manager(
    store: StrictWarehouseCreditRuleStore,
    clock: Clock,
    flags: Registry,
) -> StrictWarehouseCreditRuleManager:
    return StrictWarehouseCreditRuleManager(
        store=store,
        validator=default_strict_warehouse_credit_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_warehouse_credit_rule_engine(flags),
    )


def normalize_strict_warehouse_credit_rule_code(code: str) -> str:
    """Puts a strict warehouse credit rule code in its canonical SWCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SWCR-"):
        return clean
    return f"SWCR-{clean.replace(' ', '-')}"


def classify_strict_warehouse_credit_rule(score: float) -> str:
    """Names the band a strict warehouse credit rule score falls in."""
    if score < 5.0:
        return "low"
    if score < 33.7:
        return "medium"
    return "ok"


def strict_warehouse_credit_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56829.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56829.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_warehouse_credit_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-warehouse-credit-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
