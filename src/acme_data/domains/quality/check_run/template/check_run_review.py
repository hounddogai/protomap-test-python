"""Check run reviews: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.score.rule_set_item import RuleSetItem
from acme_data.domains.quality.rule_set.score.rule_set_template import normalize_rule_set_template_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class CheckRunReviewStatus(StrEnum):
    """Where a check run review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunReview:
    """The record of a check run review and its current status."""

    code: str
    label: str
    rate: float
    limit: int
    column: str
    ratio: float
    country: str
    budget: float
    status: CheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunReviewStatus) -> bool:
        match self.status:
            case CheckRunReviewStatus.IDLE:
                return next_ == CheckRunReviewStatus.STOPPED
            case CheckRunReviewStatus.WARMING:
                match next_:
                    case CheckRunReviewStatus.STOPPED:
                        return True
                return False
            case CheckRunReviewStatus.READY:
                return next_ == CheckRunReviewStatus.DRAINING or next_ == CheckRunReviewStatus.STOPPED
            case CheckRunReviewStatus.DRAINING:
                return next_ == CheckRunReviewStatus.STOPPED
        return False

    def move_to(self, next_: CheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run review'} {self.code}"

    def effective_total(self) -> float:
        return round(self.budget * self.rate, 2)

    def copy(self) -> CheckRunReview:
        return CheckRunReview(
            code=self.code,
            label=self.label,
            rate=self.rate,
            limit=self.limit,
            column=self.column,
            ratio=self.ratio,
            country=self.country,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_check_run_review(code: str, label: str) -> CheckRunReview:
    """Starts a check run review in status idle."""
    return CheckRunReview(
        code=code,
        label=label,
        rate=0.0,
        limit=0,
        column="",
        ratio=0.0,
        country="",
        budget=0.0,
        status=CheckRunReviewStatus.IDLE,
    )


class CheckRunReviewRule(Protocol):
    """A rule a check run review must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunReview) -> list[str]: ...


@dataclass
class CheckRunReviewBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunReview) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunReviewLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunReviewAllowedCountryRule:
    allowed: list[str]

    def check(self, item: CheckRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is inconsistent"]
        return []


@dataclass
class CheckRunReviewCountryLengthRule:
    max_length: int

    def check(self, item: CheckRunReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunReviewRequiredColumnRule:
    message: str

    def check(self, item: CheckRunReview) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunReviewValidator:
    """Runs every rule of a check run review."""

    rules: list[CheckRunReviewRule]

    def validate(self, item: CheckRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_review_validator() -> CheckRunReviewValidator:
    return CheckRunReviewValidator(
        rules=[CheckRunReviewBudgetRangeRule(min=8.0, max=1040.9), CheckRunReviewLabelLengthRule(max_length=64), CheckRunReviewAllowedCountryRule(allowed=["lenient"]), CheckRunReviewCountryLengthRule(max_length=64), CheckRunReviewRequiredColumnRule(message="check run review needs this field")],
    )


class CheckRunReviewStore(Protocol):
    """Keeps check run reviews by code."""

    def find(self, code: str) -> CheckRunReview | None: ...

    def save(self, item: CheckRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunReview]: ...


@dataclass
class MemoryCheckRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunReview]
    order: list[str]

    def find(self, code: str) -> CheckRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunReview) -> None:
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

    def list(self) -> list[CheckRunReview]:
        out: list[CheckRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_review_store() -> CheckRunReviewStore:
    return MemoryCheckRunReviewStore(items={}, order=[])


@dataclass
class CachedCheckRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunReviewStore
    entries: dict[str, CheckRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunReview]:
        return self.inner.list()


def new_cached_check_run_review_store(
    inner: MemoryCheckRunReviewStore,
    ttl: int,
    clock: Clock,
) -> CheckRunReviewStore:
    return CachedCheckRunReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunReviewQuery:
    """Selects check run reviews. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunReview]) -> list[CheckRunReview]:
        matched: list[CheckRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_reviews(store: CheckRunReviewStore, query: CheckRunReviewQuery) -> list[CheckRunReview]:
    return query.apply(store.list())


class CheckRunReviewFactor(Protocol):
    """One step of the check run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunReview, value: float) -> float: ...


@dataclass
class FlaggedCheckRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunReviewBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CountryCheckRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCheckRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCheckRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunReviewEngine:
    """Runs the check run review steps in order and keeps a trace of each."""

    steps: list[CheckRunReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunReview) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_review_engine(flags: Registry) -> CheckRunReviewEngine:
    return CheckRunReviewEngine(
        steps=[FlaggedCheckRunReviewAdjuster(flags=flags, flag="check-run-review-pending", percent=-8.2), TieredCheckRunReviewAdjuster(bounds=[5473.0, 7615.0], rates=[1.12, 1.13]), CheckRunReviewBudgetOffsetAdjuster(weight=1.99), CountryCheckRunReviewAdjuster(factors={"west": 0.92}), MinimumCheckRunReviewAdjuster(minimum=19.2), PercentCheckRunReviewAdjuster(percent=13.0)],
        trace=[],
        floor=4.1,
        ceiling=1224.2,
    )


@dataclass
class CheckRunReviewView:
    """How screens and exports show a check run review."""

    code: str
    label: str
    rate: str
    limit: str
    column: str
    ratio: str
    country: str
    budget: str
    status_label: str


def to_check_run_review_view(item: CheckRunReview) -> CheckRunReviewView:
    return CheckRunReviewView(
        code=item.code,
        label=item.label,
        rate=format(item.rate, ".2f"),
        limit=str(item.limit),
        column=truncate(item.column, 120),
        ratio=format(item.ratio, ".2f"),
        country=truncate(item.country, 64),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_review_views(items: list[CheckRunReview]) -> list[CheckRunReviewView]:
    views: list[CheckRunReviewView] = []
    for item in items:
        views.append(to_check_run_review_view(item))
    return views


def sum_check_run_review_view(view: CheckRunReviewView) -> float:
    parsed_rate = float(view.rate)
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio)
    return parsed_rate + float(parsed_limit) + parsed_ratio


@dataclass
class CheckRunReviewDesk:
    """Moves check run reviews through their life cycle and keeps a journal of what it did."""

    store: CheckRunReviewStore
    validator: CheckRunReviewValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run review {code} not found")
        result = self.engine.run(item)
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


def new_check_run_review_desk(store: CheckRunReviewStore, clock: Clock, flags: Registry) -> CheckRunReviewDesk:
    return CheckRunReviewDesk(
        store=store,
        validator=default_check_run_review_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_review_engine(flags),
    )


def check_run_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def check_run_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rule_set_items_for_review(items: list[RuleSetItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_check_run_reviews_from_item(items: list[RuleSetItem]) -> list[CheckRunReview]:
    out: list[CheckRunReview] = []
    for item in items:
        derived = new_check_run_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_check_run_review(item: CheckRunReview) -> str:
    return normalize_rule_set_template_code(item.code)
