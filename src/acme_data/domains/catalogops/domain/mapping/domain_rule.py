"""Domain rules: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.snapshot.regional_tag_policy_snapshot import (
    RegionalTagPolicySnapshot,
    classify_regional_tag_policy_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainRuleStatus(StrEnum):
    """Where a domain rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainRule:
    """The record of a domain rule and its current status."""

    code: str
    label: str
    ratio: float
    retries: int
    description: str
    timezone: str
    limit: int
    source: str
    revision: int
    cost: float
    status: DomainRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainRuleStatus) -> bool:
        match self.status:
            case DomainRuleStatus.IDLE:
                return next_ == DomainRuleStatus.WARMING or next_ == DomainRuleStatus.DRAINING
            case DomainRuleStatus.WARMING:
                match next_:
                    case DomainRuleStatus.DRAINING:
                        return True
                return False
            case DomainRuleStatus.READY:
                match next_:
                    case DomainRuleStatus.DRAINING | DomainRuleStatus.STOPPED:
                        return True
                return False
            case DomainRuleStatus.DRAINING:
                return next_ == DomainRuleStatus.STOPPED
        return False

    def move_to(self, next_: DomainRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'domain rule'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) * float(self.revision), 2)

    def copy(self) -> DomainRule:
        return DomainRule(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            retries=self.retries,
            description=self.description,
            timezone=self.timezone,
            limit=self.limit,
            source=self.source,
            revision=self.revision,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_domain_rule(code: str, label: str) -> DomainRule:
    """Starts a domain rule in status idle."""
    return DomainRule(
        code=code,
        label=label,
        ratio=0.0,
        retries=0,
        description="",
        timezone="",
        limit=0,
        source="",
        revision=0,
        cost=0.0,
        status=DomainRuleStatus.IDLE,
    )


class DomainRuleRule(Protocol):
    """A rule a domain rule must pass. Check returns its problems, or none."""

    def check(self, item: DomainRule) -> list[str]: ...


@dataclass
class DomainRuleRequiredCodeRule:
    message: str

    def check(self, item: DomainRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DomainRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class DomainRuleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DomainRule) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DomainRuleRequiredLabelRule:
    message: str

    def check(self, item: DomainRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainRuleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DomainRule) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainRuleValidator:
    """Runs every rule of a domain rule."""

    rules: list[DomainRuleRule]

    def validate(self, item: DomainRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_rule_validator() -> DomainRuleValidator:
    return DomainRuleValidator(
        rules=[DomainRuleRequiredCodeRule(message="domain rule needs an entry"), DomainRuleAllowedCodeRule(allowed=["tiered"]), DomainRuleRetriesRangeRule(min=86400, max=86400), DomainRuleRequiredLabelRule(message="domain rule needs this field"), DomainRuleRevisionRangeRule(min=255, max=1000)],
    )


class DomainRuleStore(Protocol):
    """Keeps domain rules by code."""

    def find(self, code: str) -> DomainRule | None: ...

    def save(self, item: DomainRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainRule]: ...


@dataclass
class MemoryDomainRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainRule]
    order: list[str]

    def find(self, code: str) -> DomainRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainRule) -> None:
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

    def list(self) -> list[DomainRule]:
        out: list[DomainRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_rule_store() -> DomainRuleStore:
    return MemoryDomainRuleStore(items={}, order=[])


@dataclass
class CachedDomainRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainRuleStore
    entries: dict[str, DomainRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainRule]:
        return self.inner.list()


def new_cached_domain_rule_store(inner: MemoryDomainRuleStore, ttl: int, clock: Clock) -> DomainRuleStore:
    return CachedDomainRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainRuleQuery:
    """Selects domain rules. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainRule]) -> list[DomainRule]:
        matched: list[DomainRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_rules(store: DomainRuleStore, query: DomainRuleQuery) -> list[DomainRule]:
    return query.apply(store.list())


class DomainRuleAdjuster(Protocol):
    """One step of the domain rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainRule, value: float) -> float: ...


@dataclass
class SourceDomainRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DomainRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDomainRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDomainRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainRuleEngine:
    """Runs the domain rule steps in order and keeps a trace of each."""

    steps: list[DomainRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainRule) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_rule_engine(flags: Registry) -> DomainRuleEngine:
    return DomainRuleEngine(
        steps=[SourceDomainRuleAdjuster(factors={"west": 0.97, "retail": 1.0}), RoundingDomainRuleAdjuster(step=0.5), FlaggedDomainRuleAdjuster(flags=flags, flag="domain-rule-tiered", percent=3.2)],
        trace=[],
        floor=1.8,
        ceiling=42430.4,
    )


@dataclass
class DomainRuleView:
    """How screens and exports show a domain rule."""

    code: str
    label: str
    ratio_text: str
    retries: str
    description_text: str
    timezone: str
    limit: str
    source: str
    revision: str
    cost: str
    status_label: str


def to_domain_rule_view(item: DomainRule) -> DomainRuleView:
    return DomainRuleView(
        code=item.code,
        label=truncate(item.label, 80),
        ratio_text=format(item.ratio, ".2f"),
        retries=str(item.retries),
        description_text=truncate(item.description, 40),
        timezone=item.timezone,
        limit=str(item.limit),
        source=truncate(item.source, 80),
        revision=str(item.revision),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_rule_views(items: list[DomainRule]) -> list[DomainRuleView]:
    views: list[DomainRuleView] = []
    for item in items:
        views.append(to_domain_rule_view(item))
    return views


def sum_domain_rule_view(view: DomainRuleView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_retries = int(view.retries)
    parsed_limit = int(view.limit)
    return parsed_ratio + float(parsed_retries) + float(parsed_limit)


@dataclass
class DomainRuleReport:
    """Totals of domain rules by source."""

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


def build_domain_rule_report(title: str, items: list[DomainRule], clock: Clock) -> DomainRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return DomainRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainRuleDesk:
    """Moves domain rules through their life cycle and keeps a journal of what it did."""

    store: DomainRuleStore
    validator: DomainRuleValidator
    clock: Clock
    journal: list[str]
    engine: DomainRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain rule {code} not found")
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


def new_domain_rule_desk(store: DomainRuleStore, clock: Clock, flags: Registry) -> DomainRuleDesk:
    return DomainRuleDesk(
        store=store,
        validator=default_domain_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_rule_engine(flags),
    )


def domain_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def domain_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35134.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35134.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_domain_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_domain_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_tag_policy_snapshots_for_rule(items: list[RegionalTagPolicySnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_domain_rules_from_snapshot(items: list[RegionalTagPolicySnapshot]) -> list[DomainRule]:
    out: list[DomainRule] = []
    for item in items:
        derived = new_domain_rule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_domain_rule(item: DomainRule) -> str:
    return classify_regional_tag_policy_snapshot(item.adjusted_total())
