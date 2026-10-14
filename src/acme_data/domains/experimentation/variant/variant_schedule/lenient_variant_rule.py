"""Lenient variant rules: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_override.batched_metric_plan import (
    BatchedMetricPlan,
    classify_batched_metric_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientVariantRuleStatus(StrEnum):
    """Where a lenient variant rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientVariantRule:
    """A lenient variant rule as the variant team keeps it."""

    code: str
    name: str
    limit: int
    window_days: int
    maximum: float
    channel: str
    status: LenientVariantRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientVariantRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientVariantRuleStatus) -> bool:
        match self.status:
            case LenientVariantRuleStatus.NEW:
                match next_:
                    case LenientVariantRuleStatus.QUEUED | LenientVariantRuleStatus.RUNNING:
                        return True
                return False
            case LenientVariantRuleStatus.QUEUED:
                return next_ == LenientVariantRuleStatus.DONE
            case LenientVariantRuleStatus.RUNNING:
                return next_ == LenientVariantRuleStatus.DONE
            case LenientVariantRuleStatus.DONE:
                return next_ == LenientVariantRuleStatus.FAILED
        return False

    def move_to(self, next_: LenientVariantRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient variant rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient variant rule'} {self.code}"

    def projected_load(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> LenientVariantRule:
        return LenientVariantRule(
            code=self.code,
            name=self.name,
            limit=self.limit,
            window_days=self.window_days,
            maximum=self.maximum,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_variant_rule(code: str, name: str) -> LenientVariantRule:
    """Starts a lenient variant rule in status new."""
    return LenientVariantRule(
        code=code,
        name=name,
        limit=0,
        window_days=0,
        maximum=0.0,
        channel="",
        status=LenientVariantRuleStatus.NEW,
    )


class LenientVariantRuleRule(Protocol):
    """A rule a lenient variant rule must pass. Check returns its problems, or none."""

    def check(self, item: LenientVariantRule) -> list[str]: ...


@dataclass
class LenientVariantRuleRequiredNameRule:
    message: str

    def check(self, item: LenientVariantRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantRuleNameLengthRule:
    max_length: int

    def check(self, item: LenientVariantRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantRuleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientVariantRule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientVariantRuleChannelLengthRule:
    max_length: int

    def check(self, item: LenientVariantRule) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantRuleValidator:
    """Runs every rule of a lenient variant rule."""

    rules: list[LenientVariantRuleRule]

    def validate(self, item: LenientVariantRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientVariantRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientVariantRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_variant_rule_validator() -> LenientVariantRuleValidator:
    return LenientVariantRuleValidator(
        rules=[LenientVariantRuleRequiredNameRule(message="lenient variant rule needs this field"), LenientVariantRuleNameLengthRule(max_length=80), LenientVariantRuleWindowDaysRangeRule(min=1000, max=3600), LenientVariantRuleChannelLengthRule(max_length=120)],
    )


class LenientVariantRuleStore(Protocol):
    """Keeps lenient variant rules by code."""

    def find(self, code: str) -> LenientVariantRule | None: ...

    def save(self, item: LenientVariantRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientVariantRule]: ...


@dataclass
class MemoryLenientVariantRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientVariantRule]
    order: list[str]

    def find(self, code: str) -> LenientVariantRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientVariantRule) -> None:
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

    def list(self) -> list[LenientVariantRule]:
        out: list[LenientVariantRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_variant_rule_store() -> LenientVariantRuleStore:
    return MemoryLenientVariantRuleStore(items={}, order=[])


@dataclass
class CachedLenientVariantRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientVariantRuleStore
    entries: dict[str, LenientVariantRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientVariantRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientVariantRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientVariantRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientVariantRule]:
        return self.inner.list()


def new_cached_lenient_variant_rule_store(
    inner: MemoryLenientVariantRuleStore,
    ttl: int,
    clock: Clock,
) -> LenientVariantRuleStore:
    return CachedLenientVariantRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientVariantRuleQuery:
    """Selects lenient variant rules. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientVariantRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientVariantRule]) -> list[LenientVariantRule]:
        matched: list[LenientVariantRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_variant_rules(
    store: LenientVariantRuleStore,
    query: LenientVariantRuleQuery,
) -> list[LenientVariantRule]:
    return query.apply(store.list())


class LenientVariantRuleFactor(Protocol):
    """One step of the lenient variant rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientVariantRule, value: float) -> float: ...


@dataclass
class FlaggedLenientVariantRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientVariantRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelLenientVariantRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientVariantRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientVariantRuleMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: LenientVariantRule, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapLenientVariantRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientVariantRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientVariantRuleEngine:
    """Runs the lenient variant rule steps in order and keeps a trace of each."""

    steps: list[LenientVariantRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientVariantRule) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LenientVariantRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_variant_rule_engine(flags: Registry) -> LenientVariantRuleEngine:
    return LenientVariantRuleEngine(
        steps=[FlaggedLenientVariantRuleAdjuster(flags=flags, flag="lenient-variant-rule-weighted", percent=7.7), ChannelLenientVariantRuleAdjuster(factors={"north": 1.06}), LenientVariantRuleMaximumOffsetAdjuster(weight=0.7), CapLenientVariantRuleAdjuster(cap=9976.0)],
        trace=[],
        floor=1.1,
        ceiling=57199.3,
    )


@dataclass
class LenientVariantRuleView:
    """How screens and exports show a lenient variant rule."""

    code: str
    name: str
    limit: str
    window_days: str
    maximum_text: str
    channel: str
    status_label: str


def to_lenient_variant_rule_view(item: LenientVariantRule) -> LenientVariantRuleView:
    return LenientVariantRuleView(
        code=item.code,
        name=item.name,
        limit=str(item.limit),
        window_days=str(item.window_days),
        maximum_text=format(item.maximum, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_variant_rule_views(items: list[LenientVariantRule]) -> list[LenientVariantRuleView]:
    views: list[LenientVariantRuleView] = []
    for item in items:
        views.append(to_lenient_variant_rule_view(item))
    return views


def sum_lenient_variant_rule_view(view: LenientVariantRuleView) -> float:
    parsed_limit = int(view.limit)
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_limit) + float(parsed_window_days) + parsed_maximum


@dataclass
class LenientVariantRuleReport:
    """Totals of lenient variant rules by channel."""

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


def build_lenient_variant_rule_report(
    title: str,
    items: list[LenientVariantRule],
    clock: Clock,
) -> LenientVariantRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientVariantRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientVariantRuleService:
    """Moves lenient variant rules through their life cycle and keeps a journal of what it did."""

    store: LenientVariantRuleStore
    validator: LenientVariantRuleValidator
    clock: Clock
    journal: list[str]
    engine: LenientVariantRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientVariantRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientVariantRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant rule {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_variant_rule_service(
    store: LenientVariantRuleStore,
    clock: Clock,
    flags: Registry,
) -> LenientVariantRuleService:
    return LenientVariantRuleService(
        store=store,
        validator=default_lenient_variant_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_variant_rule_engine(flags),
    )


def normalize_lenient_variant_rule_code(code: str) -> str:
    """Puts a lenient variant rule code in its canonical LVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVR-"):
        return clean
    return f"LVR-{clean.replace(' ', '-')}"


def lenient_variant_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_variant_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def lenient_variant_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75363.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75363.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_metric_plans_for_rule(items: list[BatchedMetricPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_lenient_variant_rules_from_plan(items: list[BatchedMetricPlan]) -> list[LenientVariantRule]:
    out: list[LenientVariantRule] = []
    for item in items:
        derived = new_lenient_variant_rule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_lenient_variant_rule(item: LenientVariantRule) -> str:
    return classify_batched_metric_plan(item.projected_load())
