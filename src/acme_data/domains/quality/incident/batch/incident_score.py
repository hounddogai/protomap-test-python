"""Incident scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.batch.check_run_rule import classify_check_run_rule
from acme_data.domains.quality.check_run.batch.seasonal_check_run_review import SeasonalCheckRunReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class IncidentScoreStatus(StrEnum):
    """Where a incident score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IncidentScore:
    """A incident score. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    sample_rate: float
    feature_name: str
    contact_email: str
    weight: float
    description: str
    phone: str
    status: IncidentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IncidentScoreStatus) -> bool:
        match self.status:
            case IncidentScoreStatus.OPEN:
                match next_:
                    case IncidentScoreStatus.REOPENED | IncidentScoreStatus.ARCHIVED:
                        return True
                return False
            case IncidentScoreStatus.IN_REVIEW:
                match next_:
                    case IncidentScoreStatus.ARCHIVED:
                        return True
                return False
            case IncidentScoreStatus.RESOLVED:
                return next_ == IncidentScoreStatus.REOPENED
            case IncidentScoreStatus.REOPENED:
                match next_:
                    case IncidentScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(self.rate + self.sample_rate, 2)

    def copy(self) -> IncidentScore:
        return IncidentScore(
            code=self.code,
            name=self.name,
            rate=self.rate,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            contact_email=self.contact_email,
            weight=self.weight,
            description=self.description,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_incident_score(code: str, name: str) -> IncidentScore:
    """Starts a incident score in status open."""
    return IncidentScore(
        code=code,
        name=name,
        rate=0.0,
        sample_rate=0.0,
        feature_name="",
        contact_email="",
        weight=0.0,
        description="",
        phone="",
        status=IncidentScoreStatus.OPEN,
    )


class IncidentScoreRule(Protocol):
    """A rule a incident score must pass. Check returns its problems, or none."""

    def check(self, item: IncidentScore) -> list[str]: ...


@dataclass
class IncidentScoreFeatureNameLengthRule:
    max_length: int

    def check(self, item: IncidentScore) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IncidentScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class IncidentScoreCodePrefixRule:
    prefix: str

    def check(self, item: IncidentScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentScoreRateRangeRule:
    min: float
    max: float

    def check(self, item: IncidentScore) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentScoreSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: IncidentScore) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class IncidentScoreValidator:
    """Runs every rule of a incident score."""

    rules: list[IncidentScoreRule]

    def validate(self, item: IncidentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_score_validator() -> IncidentScoreValidator:
    return IncidentScoreValidator(
        rules=[IncidentScoreFeatureNameLengthRule(max_length=255), IncidentScoreAllowedCodeRule(allowed=[]), IncidentScoreCodePrefixRule(prefix="OPS"), IncidentScoreRateRangeRule(min=9.6, max=3328.0), IncidentScoreSampleRateRangeRule(min=6.8, max=1191.6)],
    )


class IncidentScoreStore(Protocol):
    """Keeps incident scores by code."""

    def find(self, code: str) -> IncidentScore | None: ...

    def save(self, item: IncidentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentScore]: ...


@dataclass
class MemoryIncidentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentScore]
    order: list[str]

    def find(self, code: str) -> IncidentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentScore) -> None:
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

    def list(self) -> list[IncidentScore]:
        out: list[IncidentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_score_store() -> IncidentScoreStore:
    return MemoryIncidentScoreStore(items={}, order=[])


@dataclass
class CachedIncidentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentScoreStore
    entries: dict[str, IncidentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentScore]:
        return self.inner.list()


def new_cached_incident_score_store(inner: MemoryIncidentScoreStore, ttl: int, clock: Clock) -> IncidentScoreStore:
    return CachedIncidentScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentScoreQuery:
    """Selects incident scores. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentScore]) -> list[IncidentScore]:
        matched: list[IncidentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_scores(store: IncidentScoreStore, query: IncidentScoreQuery) -> list[IncidentScore]:
    return query.apply(store.list())


class IncidentScoreAdjuster(Protocol):
    """One step of the incident score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentScore, value: float) -> float: ...


@dataclass
class MinimumIncidentScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameIncidentScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: IncidentScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedIncidentScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentIncidentScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIncidentScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IncidentScoreRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: IncidentScore, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class IncidentScoreEngine:
    """Runs the incident score steps in order and keeps a trace of each."""

    steps: list[IncidentScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentScore) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[IncidentScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_score_engine(flags: Registry) -> IncidentScoreEngine:
    return IncidentScoreEngine(
        steps=[MinimumIncidentScoreAdjuster(minimum=28.1), NameIncidentScoreAdjuster(factors={"west": 1.03, "central": 1.26, "online": 1.05}), FlaggedIncidentScoreAdjuster(flags=flags, flag="incident-score-seasonal", percent=8.7), PercentIncidentScoreAdjuster(percent=17.3), RoundingIncidentScoreAdjuster(step=0.25), IncidentScoreRateOffsetAdjuster(weight=1.63)],
        trace=[],
        floor=3.5,
        ceiling=11358.0,
    )


@dataclass
class IncidentScoreView:
    """How screens and exports show a incident score."""

    code: str
    name_text: str
    rate_text: str
    sample_rate_text: str
    feature_name: str
    contact_email: str
    weight: str
    description: str
    phone_text: str
    status_label: str


def to_incident_score_view(item: IncidentScore) -> IncidentScoreView:
    return IncidentScoreView(
        code=item.code,
        name_text=item.name,
        rate_text=format(item.rate, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        feature_name=item.feature_name,
        contact_email=item.contact_email,
        weight=format(item.weight, ".2f"),
        description=item.description,
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_incident_score_views(items: list[IncidentScore]) -> list[IncidentScoreView]:
    views: list[IncidentScoreView] = []
    for item in items:
        views.append(to_incident_score_view(item))
    return views


def sum_incident_score_view(view: IncidentScoreView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight)
    return parsed_rate + parsed_sample_rate + parsed_weight


@dataclass
class IncidentScoreManager:
    """Moves incident scores through their life cycle and keeps a journal of what it did."""

    store: IncidentScoreStore
    validator: IncidentScoreValidator
    clock: Clock
    journal: list[str]
    engine: IncidentScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident score {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident score {code} not found")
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


def new_incident_score_manager(store: IncidentScoreStore, clock: Clock, flags: Registry) -> IncidentScoreManager:
    return IncidentScoreManager(
        store=store,
        validator=default_incident_score_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_score_engine(flags),
    )


def merge_incident_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30430.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30430.0:
            break
        spent += amount
        accepted += 1
    return accepted


def incident_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_seasonal_check_run_reviews_for_score(items: list[SeasonalCheckRunReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_incident_scores_from_review(items: list[SeasonalCheckRunReview]) -> list[IncidentScore]:
    out: list[IncidentScore] = []
    for item in items:
        derived = new_incident_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_incident_score(item: IncidentScore) -> str:
    return classify_check_run_rule(item.weighted_value())
