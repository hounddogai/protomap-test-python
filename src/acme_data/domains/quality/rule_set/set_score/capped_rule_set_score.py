"""Capped rule set scores: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedRuleSetScoreStatus(StrEnum):
    """Where a capped rule set score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedRuleSetScore:
    """The record of a capped rule set score and its current status."""

    code: str
    label: str
    budget: float
    tags: list[str]
    contact_email: str
    created_at: int
    discount: float
    grace_days: int
    status: CappedRuleSetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetScoreStatus) -> bool:
        match self.status:
            case CappedRuleSetScoreStatus.IDLE:
                return next_ == CappedRuleSetScoreStatus.READY or next_ == CappedRuleSetScoreStatus.DRAINING
            case CappedRuleSetScoreStatus.WARMING:
                match next_:
                    case CappedRuleSetScoreStatus.READY:
                        return True
                return False
            case CappedRuleSetScoreStatus.READY:
                match next_:
                    case CappedRuleSetScoreStatus.DRAINING | CappedRuleSetScoreStatus.STOPPED:
                        return True
                return False
            case CappedRuleSetScoreStatus.DRAINING:
                match next_:
                    case CappedRuleSetScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRuleSetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped rule set score'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.created_at) * float(self.grace_days), 2)

    def copy(self) -> CappedRuleSetScore:
        return CappedRuleSetScore(
            code=self.code,
            label=self.label,
            budget=self.budget,
            tags=self.tags,
            contact_email=self.contact_email,
            created_at=self.created_at,
            discount=self.discount,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_rule_set_score(code: str, label: str) -> CappedRuleSetScore:
    """Starts a capped rule set score in status idle."""
    return CappedRuleSetScore(
        code=code,
        label=label,
        budget=0.0,
        tags=[],
        contact_email="",
        created_at=0,
        discount=0.0,
        grace_days=0,
        status=CappedRuleSetScoreStatus.IDLE,
    )


class CappedRuleSetScoreRule(Protocol):
    """A rule a capped rule set score must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetScore) -> list[str]: ...


@dataclass
class CappedRuleSetScoreCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedRuleSetScore) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRuleSetScoreRequiredLabelRule:
    message: str

    def check(self, item: CappedRuleSetScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetScoreGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedRuleSetScore) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRuleSetScoreLabelLengthRule:
    max_length: int

    def check(self, item: CappedRuleSetScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRuleSetScoreCodeLengthRule:
    max_length: int

    def check(self, item: CappedRuleSetScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRuleSetScoreValidator:
    """Runs every rule of a capped rule set score."""

    rules: list[CappedRuleSetScoreRule]

    def validate(self, item: CappedRuleSetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRuleSetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_score_validator() -> CappedRuleSetScoreValidator:
    return CappedRuleSetScoreValidator(
        rules=[CappedRuleSetScoreCreatedAtRangeRule(min=1000, max=1000), CappedRuleSetScoreRequiredLabelRule(message="capped rule set score needs this field"), CappedRuleSetScoreGraceDaysRangeRule(min=1000, max=1000), CappedRuleSetScoreLabelLengthRule(max_length=3600), CappedRuleSetScoreCodeLengthRule(max_length=120)],
    )


class CappedRuleSetScoreStore(Protocol):
    """Keeps capped rule set scores by code."""

    def find(self, code: str) -> CappedRuleSetScore | None: ...

    def save(self, item: CappedRuleSetScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetScore]: ...


@dataclass
class MemoryCappedRuleSetScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetScore]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetScore) -> None:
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

    def list(self) -> list[CappedRuleSetScore]:
        out: list[CappedRuleSetScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_score_store() -> CappedRuleSetScoreStore:
    return MemoryCappedRuleSetScoreStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetScoreStore
    entries: dict[str, CappedRuleSetScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetScore]:
        return self.inner.list()


def new_cached_capped_rule_set_score_store(
    inner: MemoryCappedRuleSetScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetScoreStore:
    return CachedCappedRuleSetScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetScoreQuery:
    """Selects capped rule set scores. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetScore]) -> list[CappedRuleSetScore]:
        matched: list[CappedRuleSetScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_scores(
    store: CappedRuleSetScoreStore,
    query: CappedRuleSetScoreQuery,
) -> list[CappedRuleSetScore]:
    return query.apply(store.list())


class CappedRuleSetScoreAdjuster(Protocol):
    """One step of the capped rule set score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRuleSetScore, value: float) -> float: ...


@dataclass
class RoundingCappedRuleSetScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRuleSetScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCappedRuleSetScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedRuleSetScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedRuleSetScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedRuleSetScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedRuleSetScoreDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CappedRuleSetScore, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CappedRuleSetScoreEngine:
    """Runs the capped rule set score steps in order and keeps a trace of each."""

    steps: list[CappedRuleSetScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedRuleSetScore) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedRuleSetScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_rule_set_score_engine(flags: Registry) -> CappedRuleSetScoreEngine:
    return CappedRuleSetScoreEngine(
        steps=[RoundingCappedRuleSetScoreAdjuster(step=0.1), PercentCappedRuleSetScoreAdjuster(percent=22.9), FlaggedCappedRuleSetScoreAdjuster(flags=flags, flag="capped-rule-set-score-weighted", percent=8.3), CappedRuleSetScoreDiscountOffsetAdjuster(weight=1.47)],
        trace=[],
        floor=2.9,
        ceiling=40433.6,
    )


@dataclass
class CappedRuleSetScoreView:
    """How screens and exports show a capped rule set score."""

    code: str
    label: str
    budget_text: str
    contact_email_text: str
    created_at: str
    discount: str
    grace_days: str
    status_label: str


def to_capped_rule_set_score_view(item: CappedRuleSetScore) -> CappedRuleSetScoreView:
    return CappedRuleSetScoreView(
        code=truncate(item.code, 64),
        label=item.label,
        budget_text=format(item.budget, ".2f"),
        contact_email_text=truncate(item.contact_email, 64),
        created_at=str(item.created_at),
        discount=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_capped_rule_set_score_views(items: list[CappedRuleSetScore]) -> list[CappedRuleSetScoreView]:
    views: list[CappedRuleSetScoreView] = []
    for item in items:
        views.append(to_capped_rule_set_score_view(item))
    return views


def sum_capped_rule_set_score_view(view: CappedRuleSetScoreView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_created_at = int(view.created_at)
    parsed_discount = float(view.discount)
    return parsed_budget + float(parsed_created_at) + parsed_discount


@dataclass
class CappedRuleSetScoreManager:
    """Moves capped rule set scores through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetScoreStore
    validator: CappedRuleSetScoreValidator
    clock: Clock
    journal: list[str]
    engine: CappedRuleSetScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set score {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set score {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_rule_set_score_manager(
    store: CappedRuleSetScoreStore,
    clock: Clock,
    flags: Registry,
) -> CappedRuleSetScoreManager:
    return CappedRuleSetScoreManager(
        store=store,
        validator=default_capped_rule_set_score_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_rule_set_score_engine(flags),
    )


def probe_capped_rule_set_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-rule-set-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_rule_set_score_code(code: str) -> str:
    """Puts a capped rule set score code in its canonical CRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRSS-"):
        return clean
    return f"CRSS-{clean.replace(' ', '-')}"


def capped_rule_set_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
