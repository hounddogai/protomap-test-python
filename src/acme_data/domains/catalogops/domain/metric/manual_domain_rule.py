"""Manual domain rules: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualDomainRuleStatus(StrEnum):
    """Where a manual domain rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualDomainRule:
    """The record of a manual domain rule and its current status."""

    code: str
    name: str
    accuracy: float
    rate: float
    ratio: float
    external_ref: str
    maximum: float
    currency: str
    status: ManualDomainRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDomainRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualDomainRuleStatus) -> bool:
        match self.status:
            case ManualDomainRuleStatus.IDLE:
                match next_:
                    case ManualDomainRuleStatus.STOPPED:
                        return True
                return False
            case ManualDomainRuleStatus.WARMING:
                match next_:
                    case ManualDomainRuleStatus.DRAINING | ManualDomainRuleStatus.STOPPED:
                        return True
                return False
            case ManualDomainRuleStatus.READY:
                return next_ == ManualDomainRuleStatus.DRAINING
            case ManualDomainRuleStatus.DRAINING:
                return next_ == ManualDomainRuleStatus.STOPPED
        return False

    def move_to(self, next_: ManualDomainRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual domain rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual domain rule'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.maximum - self.accuracy, 2)

    def copy(self) -> ManualDomainRule:
        return ManualDomainRule(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            rate=self.rate,
            ratio=self.ratio,
            external_ref=self.external_ref,
            maximum=self.maximum,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_domain_rule(code: str, name: str) -> ManualDomainRule:
    """Starts a manual domain rule in status idle."""
    return ManualDomainRule(
        code=code,
        name=name,
        accuracy=0.0,
        rate=0.0,
        ratio=0.0,
        external_ref="",
        maximum=0.0,
        currency="",
        status=ManualDomainRuleStatus.IDLE,
    )


class ManualDomainRuleRule(Protocol):
    """A rule a manual domain rule must pass. Check returns its problems, or none."""

    def check(self, item: ManualDomainRule) -> list[str]: ...


@dataclass
class ManualDomainRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ManualDomainRule) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDomainRuleAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ManualDomainRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is stale"]
        return []


@dataclass
class ManualDomainRuleCodePrefixRule:
    prefix: str

    def check(self, item: ManualDomainRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDomainRuleValidator:
    """Runs every rule of a manual domain rule."""

    rules: list[ManualDomainRuleRule]

    def validate(self, item: ManualDomainRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDomainRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDomainRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_domain_rule_validator() -> ManualDomainRuleValidator:
    return ManualDomainRuleValidator(
        rules=[ManualDomainRuleMaximumRangeRule(min=6.8, max=3223.5), ManualDomainRuleAllowedExternalRefRule(allowed=["global", "batched", "weighted"]), ManualDomainRuleCodePrefixRule(prefix="ACM")],
    )


class ManualDomainRuleStore(Protocol):
    """Keeps manual domain rules by code."""

    def find(self, code: str) -> ManualDomainRule | None: ...

    def save(self, item: ManualDomainRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDomainRule]: ...


@dataclass
class MemoryManualDomainRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDomainRule]
    order: list[str]

    def find(self, code: str) -> ManualDomainRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDomainRule) -> None:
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

    def list(self) -> list[ManualDomainRule]:
        out: list[ManualDomainRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_domain_rule_store() -> ManualDomainRuleStore:
    return MemoryManualDomainRuleStore(items={}, order=[])


@dataclass
class CachedManualDomainRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDomainRuleStore
    entries: dict[str, ManualDomainRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDomainRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDomainRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDomainRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDomainRule]:
        return self.inner.list()


def new_cached_manual_domain_rule_store(
    inner: MemoryManualDomainRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualDomainRuleStore:
    return CachedManualDomainRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualDomainRuleQuery:
    """Selects manual domain rules. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDomainRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDomainRule]) -> list[ManualDomainRule]:
        matched: list[ManualDomainRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_domain_rules(store: ManualDomainRuleStore, query: ManualDomainRuleQuery) -> list[ManualDomainRule]:
    return query.apply(store.list())


class ManualDomainRuleModifier(Protocol):
    """One step of the manual domain rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDomainRule, value: float) -> float: ...


@dataclass
class FlaggedManualDomainRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDomainRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualDomainRuleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ManualDomainRule, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredManualDomainRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDomainRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualDomainRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualDomainRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualDomainRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDomainRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDomainRuleEngine:
    """Runs the manual domain rule steps in order and keeps a trace of each."""

    steps: list[ManualDomainRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualDomainRule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDomainRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_domain_rule_engine(flags: Registry) -> ManualDomainRuleEngine:
    return ManualDomainRuleEngine(
        steps=[FlaggedManualDomainRuleAdjuster(flags=flags, flag="manual-domain-rule-legacy", percent=6.0), ManualDomainRuleRateOffsetAdjuster(weight=0.91), TieredManualDomainRuleAdjuster(bounds=[2443.0, 3512.0, 5645.0], rates=[1.01, 1.09, 0.97]), NameManualDomainRuleAdjuster(factors={"east": 1.18, "online": 0.8}), RoundingManualDomainRuleAdjuster(step=0.5)],
        trace=[],
        floor=0.3,
        ceiling=41066.9,
    )


@dataclass
class ManualDomainRuleView:
    """How screens and exports show a manual domain rule."""

    code: str
    name_text: str
    accuracy: str
    rate: str
    ratio_text: str
    external_ref: str
    maximum_text: str
    currency: str
    status_label: str


def to_manual_domain_rule_view(item: ManualDomainRule) -> ManualDomainRuleView:
    return ManualDomainRuleView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        rate=format(item.rate, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        external_ref=item.external_ref,
        maximum_text=format(item.maximum, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_manual_domain_rule_views(items: list[ManualDomainRule]) -> list[ManualDomainRuleView]:
    views: list[ManualDomainRuleView] = []
    for item in items:
        views.append(to_manual_domain_rule_view(item))
    return views


def sum_manual_domain_rule_view(view: ManualDomainRuleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_rate = float(view.rate)
    parsed_ratio = float(view.ratio_text)
    return parsed_accuracy + parsed_rate + parsed_ratio


def manual_domain_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_manual_domain_rule(score: float) -> str:
    """Names the band a manual domain rule score falls in."""
    if score < 3.6:
        return "critical"
    if score < 11.7:
        return "minimal"
    if score < 56.2:
        return "low"
    return "elevated"


def merge_manual_domain_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
