"""Query plan rules: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanRuleStatus(StrEnum):
    """Where a query plan rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanRule:
    """One query plan rule, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    tags: list[str]
    category: str
    attributes: dict[str, str]
    score: float
    status: QueryPlanRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanRuleStatus) -> bool:
        match self.status:
            case QueryPlanRuleStatus.REQUESTED:
                return next_ == QueryPlanRuleStatus.GRANTED
            case QueryPlanRuleStatus.GRANTED:
                match next_:
                    case QueryPlanRuleStatus.REVOKED:
                        return True
                return False
            case QueryPlanRuleStatus.REVOKED:
                return next_ == QueryPlanRuleStatus.EXPIRED
        return False

    def move_to(self, next_: QueryPlanRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan rule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> QueryPlanRule:
        return QueryPlanRule(
            code=self.code,
            title=self.title,
            channel=self.channel,
            tags=self.tags,
            category=self.category,
            attributes=self.attributes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_rule(code: str, title: str) -> QueryPlanRule:
    """Starts a query plan rule in status requested."""
    return QueryPlanRule(
        code=code,
        title=title,
        channel="",
        tags=[],
        category="",
        attributes={},
        score=0.0,
        status=QueryPlanRuleStatus.REQUESTED,
    )


class QueryPlanRuleRule(Protocol):
    """A rule a query plan rule must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanRule) -> list[str]: ...


@dataclass
class QueryPlanRuleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: QueryPlanRule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class QueryPlanRuleChannelLengthRule:
    max_length: int

    def check(self, item: QueryPlanRule) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRuleScoreRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanRule) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanRuleRequiredCategoryRule:
    message: str

    def check(self, item: QueryPlanRule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanRuleValidator:
    """Runs every rule of a query plan rule."""

    rules: list[QueryPlanRuleRule]

    def validate(self, item: QueryPlanRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_rule_validator() -> QueryPlanRuleValidator:
    return QueryPlanRuleValidator(
        rules=[QueryPlanRuleTagsLimitRule(max_count=32, banned=[]), QueryPlanRuleChannelLengthRule(max_length=80), QueryPlanRuleScoreRangeRule(min=8.9, max=1682.8), QueryPlanRuleRequiredCategoryRule(message="query plan rule needs an entry")],
    )


class QueryPlanRuleStore(Protocol):
    """Keeps query plan rules by code."""

    def find(self, code: str) -> QueryPlanRule | None: ...

    def save(self, item: QueryPlanRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanRule]: ...


@dataclass
class MemoryQueryPlanRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanRule]
    order: list[str]

    def find(self, code: str) -> QueryPlanRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanRule) -> None:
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

    def list(self) -> list[QueryPlanRule]:
        out: list[QueryPlanRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_rule_store() -> QueryPlanRuleStore:
    return MemoryQueryPlanRuleStore(items={}, order=[])


@dataclass
class CachedQueryPlanRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanRuleStore
    entries: dict[str, QueryPlanRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanRule]:
        return self.inner.list()


def new_cached_query_plan_rule_store(inner: MemoryQueryPlanRuleStore, ttl: int, clock: Clock) -> QueryPlanRuleStore:
    return CachedQueryPlanRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanRuleQuery:
    """Selects query plan rules. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanRule]) -> list[QueryPlanRule]:
        matched: list[QueryPlanRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_rules(store: QueryPlanRuleStore, query: QueryPlanRuleQuery) -> list[QueryPlanRule]:
    return query.apply(store.list())


class QueryPlanRuleModifier(Protocol):
    """One step of the query plan rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanRule, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapQueryPlanRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanRuleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: QueryPlanRule, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class QueryPlanRuleEngine:
    """Runs the query plan rule steps in order and keeps a trace of each."""

    steps: list[QueryPlanRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanRule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_rule_engine(flags: Registry) -> QueryPlanRuleEngine:
    return QueryPlanRuleEngine(
        steps=[FlaggedQueryPlanRuleAdjuster(flags=flags, flag="query-plan-rule-lenient", percent=2.6), TieredQueryPlanRuleAdjuster(bounds=[7780.0, 8561.0], rates=[1.04, 1.07]), CapQueryPlanRuleAdjuster(cap=35215.0), QueryPlanRuleScoreOffsetAdjuster(weight=0.14)],
        trace=[],
        floor=2.7,
        ceiling=25455.3,
    )


@dataclass
class QueryPlanRuleReport:
    """Totals of query plan rules by channel."""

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


def build_query_plan_rule_report(title: str, items: list[QueryPlanRule], clock: Clock) -> QueryPlanRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanRuleDesk:
    """Moves query plan rules through their life cycle and keeps a journal of what it did."""

    store: QueryPlanRuleStore
    validator: QueryPlanRuleValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan rule {code} not found")
        result = self.engine.price(item)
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


def new_query_plan_rule_desk(store: QueryPlanRuleStore, clock: Clock, flags: Registry) -> QueryPlanRuleDesk:
    return QueryPlanRuleDesk(
        store=store,
        validator=default_query_plan_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_rule_engine(flags),
    )


def query_plan_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76331.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76331.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_plan_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_query_plan_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
