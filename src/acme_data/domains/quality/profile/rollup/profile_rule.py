"""Profile rules: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ProfileRuleStatus(StrEnum):
    """Where a profile rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ProfileRule:
    """A profile rule as the profile team keeps it."""

    code: str
    name: str
    summary: str
    locale: str
    rate: float
    status: ProfileRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ProfileRuleStatus) -> bool:
        match self.status:
            case ProfileRuleStatus.PROPOSED:
                match next_:
                    case ProfileRuleStatus.APPROVED | ProfileRuleStatus.REJECTED:
                        return True
                return False
            case ProfileRuleStatus.APPROVED:
                return next_ == ProfileRuleStatus.REJECTED
            case ProfileRuleStatus.REJECTED:
                return next_ == ProfileRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ProfileRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> ProfileRule:
        return ProfileRule(
            code=self.code,
            name=self.name,
            summary=self.summary,
            locale=self.locale,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_profile_rule(code: str, name: str) -> ProfileRule:
    """Starts a profile rule in status proposed."""
    return ProfileRule(code=code, name=name, summary="", locale="", rate=0.0, status=ProfileRuleStatus.PROPOSED)


class ProfileRuleRule(Protocol):
    """A rule a profile rule must pass. Check returns its problems, or none."""

    def check(self, item: ProfileRule) -> list[str]: ...


@dataclass
class ProfileRuleRequiredNameRule:
    message: str

    def check(self, item: ProfileRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileRuleCodeLengthRule:
    max_length: int

    def check(self, item: ProfileRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileRuleRequiredLocaleRule:
    message: str

    def check(self, item: ProfileRule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileRuleRateRangeRule:
    min: float
    max: float

    def check(self, item: ProfileRule) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ProfileRuleSummaryLengthRule:
    max_length: int

    def check(self, item: ProfileRule) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileRuleValidator:
    """Runs every rule of a profile rule."""

    rules: list[ProfileRuleRule]

    def validate(self, item: ProfileRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_rule_validator() -> ProfileRuleValidator:
    return ProfileRuleValidator(
        rules=[ProfileRuleRequiredNameRule(message="profile rule needs a value"), ProfileRuleCodeLengthRule(max_length=16), ProfileRuleRequiredLocaleRule(message="profile rule needs this field"), ProfileRuleRateRangeRule(min=0.3, max=3958.8), ProfileRuleSummaryLengthRule(max_length=32)],
    )


class ProfileRuleStore(Protocol):
    """Keeps profile rules by code."""

    def find(self, code: str) -> ProfileRule | None: ...

    def save(self, item: ProfileRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileRule]: ...


@dataclass
class MemoryProfileRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileRule]
    order: list[str]

    def find(self, code: str) -> ProfileRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileRule) -> None:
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

    def list(self) -> list[ProfileRule]:
        out: list[ProfileRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_rule_store() -> ProfileRuleStore:
    return MemoryProfileRuleStore(items={}, order=[])


@dataclass
class CachedProfileRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileRuleStore
    entries: dict[str, ProfileRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileRule]:
        return self.inner.list()


def new_cached_profile_rule_store(inner: MemoryProfileRuleStore, ttl: int, clock: Clock) -> ProfileRuleStore:
    return CachedProfileRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileRuleQuery:
    """Selects profile rules. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileRule]) -> list[ProfileRule]:
        matched: list[ProfileRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_rules(store: ProfileRuleStore, query: ProfileRuleQuery) -> list[ProfileRule]:
    return query.apply(store.list())


class ProfileRuleStep(Protocol):
    """One step of the profile rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileRule, value: float) -> float: ...


@dataclass
class FlaggedProfileRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingProfileRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleProfileRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ProfileRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapProfileRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ProfileRuleEngine:
    """Runs the profile rule steps in order and keeps a trace of each."""

    steps: list[ProfileRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileRule) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ProfileRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_rule_engine(flags: Registry) -> ProfileRuleEngine:
    return ProfileRuleEngine(
        steps=[FlaggedProfileRuleAdjuster(flags=flags, flag="profile-rule-weighted", percent=-8.2), RoundingProfileRuleAdjuster(step=0.1), LocaleProfileRuleAdjuster(factors={"north": 0.84}), CapProfileRuleAdjuster(cap=43946.0)],
        trace=[],
        floor=2.9,
        ceiling=83732.2,
    )


@dataclass
class ProfileRuleView:
    """How screens and exports show a profile rule."""

    code: str
    name: str
    summary: str
    locale: str
    rate: str
    status_label: str


def to_profile_rule_view(item: ProfileRule) -> ProfileRuleView:
    return ProfileRuleView(
        code=truncate(item.code, 80),
        name=item.name,
        summary=item.summary,
        locale=item.locale,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_rule_views(items: list[ProfileRule]) -> list[ProfileRuleView]:
    views: list[ProfileRuleView] = []
    for item in items:
        views.append(to_profile_rule_view(item))
    return views


def sum_profile_rule_view(view: ProfileRuleView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class ProfileRuleManager:
    """Moves profile rules through their life cycle and keeps a journal of what it did."""

    store: ProfileRuleStore
    validator: ProfileRuleValidator
    clock: Clock
    journal: list[str]
    engine: ProfileRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile rule {code} not found")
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


def new_profile_rule_manager(store: ProfileRuleStore, clock: Clock, flags: Registry) -> ProfileRuleManager:
    return ProfileRuleManager(
        store=store,
        validator=default_profile_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_rule_engine(flags),
    )


def profile_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_profile_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
