"""Feature view rules: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewRuleStatus(StrEnum):
    """Where a feature view rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewRule:
    """A feature view rule as the feature view team keeps it."""

    code: str
    name: str
    version: int
    description: str
    sequence: int
    ceiling: float
    external_ref: str
    archived: bool
    status: FeatureViewRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewRuleStatus) -> bool:
        match self.status:
            case FeatureViewRuleStatus.OPEN:
                return next_ == FeatureViewRuleStatus.RESOLVED
            case FeatureViewRuleStatus.IN_REVIEW:
                match next_:
                    case FeatureViewRuleStatus.REOPENED | FeatureViewRuleStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewRuleStatus.RESOLVED:
                return next_ == FeatureViewRuleStatus.REOPENED or next_ == FeatureViewRuleStatus.ARCHIVED
            case FeatureViewRuleStatus.REOPENED:
                match next_:
                    case FeatureViewRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.ceiling * float(self.version), 2)

    def copy(self) -> FeatureViewRule:
        return FeatureViewRule(
            code=self.code,
            name=self.name,
            version=self.version,
            description=self.description,
            sequence=self.sequence,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_rule(code: str, name: str) -> FeatureViewRule:
    """Starts a feature view rule in status open."""
    return FeatureViewRule(
        code=code,
        name=name,
        version=0,
        description="",
        sequence=0,
        ceiling=0.0,
        external_ref="",
        archived=False,
        status=FeatureViewRuleStatus.OPEN,
    )


class FeatureViewRuleRule(Protocol):
    """A rule a feature view rule must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewRule) -> list[str]: ...


@dataclass
class FeatureViewRuleExternalRefLengthRule:
    max_length: int

    def check(self, item: FeatureViewRule) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewRuleRequiredExternalRefRule:
    message: str

    def check(self, item: FeatureViewRule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewRuleRequiredDescriptionRule:
    message: str

    def check(self, item: FeatureViewRule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: FeatureViewRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewRuleAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: FeatureViewRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is expired"]
        return []


@dataclass
class FeatureViewRuleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewRule) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewRuleValidator:
    """Runs every rule of a feature view rule."""

    rules: list[FeatureViewRuleRule]

    def validate(self, item: FeatureViewRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_rule_validator() -> FeatureViewRuleValidator:
    return FeatureViewRuleValidator(
        rules=[FeatureViewRuleExternalRefLengthRule(max_length=16), FeatureViewRuleRequiredExternalRefRule(message="feature view rule needs a value"), FeatureViewRuleRequiredDescriptionRule(message="feature view rule needs a value"), FeatureViewRuleDescriptionLengthRule(max_length=255), FeatureViewRuleAllowedExternalRefRule(allowed=["capped"]), FeatureViewRuleCeilingRangeRule(min=1.3, max=3449.9)],
    )


class FeatureViewRuleStore(Protocol):
    """Keeps feature view rules by code."""

    def find(self, code: str) -> FeatureViewRule | None: ...

    def save(self, item: FeatureViewRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewRule]: ...


@dataclass
class MemoryFeatureViewRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewRule]
    order: list[str]

    def find(self, code: str) -> FeatureViewRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewRule) -> None:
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

    def list(self) -> list[FeatureViewRule]:
        out: list[FeatureViewRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_rule_store() -> FeatureViewRuleStore:
    return MemoryFeatureViewRuleStore(items={}, order=[])


@dataclass
class CachedFeatureViewRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewRuleStore
    entries: dict[str, FeatureViewRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewRule]:
        return self.inner.list()


def new_cached_feature_view_rule_store(
    inner: MemoryFeatureViewRuleStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewRuleStore:
    return CachedFeatureViewRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewRuleQuery:
    """Selects feature view rules. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewRule]) -> list[FeatureViewRule]:
        matched: list[FeatureViewRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_rules(store: FeatureViewRuleStore, query: FeatureViewRuleQuery) -> list[FeatureViewRule]:
    return query.apply(store.list())


class FeatureViewRuleModifier(Protocol):
    """One step of the feature view rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewRule, value: float) -> float: ...


@dataclass
class RoundingFeatureViewRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameFeatureViewRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFeatureViewRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFeatureViewRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFeatureViewRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFeatureViewRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewRuleEngine:
    """Runs the feature view rule steps in order and keeps a trace of each."""

    steps: list[FeatureViewRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewRule) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[FeatureViewRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_rule_engine(flags: Registry) -> FeatureViewRuleEngine:
    return FeatureViewRuleEngine(
        steps=[RoundingFeatureViewRuleAdjuster(step=5.0), NameFeatureViewRuleAdjuster(factors={"west": 0.84, "south": 1.33}), MinimumFeatureViewRuleAdjuster(minimum=30.1), TieredFeatureViewRuleAdjuster(bounds=[1513.0, 7316.0, 7475.0, 7872.0], rates=[1.08, 1.01, 0.95, 1.13]), FlaggedFeatureViewRuleAdjuster(flags=flags, flag="feature-view-rule-regional", percent=3.4), PercentFeatureViewRuleAdjuster(percent=-22.9)],
        trace=[],
        floor=3.4,
        ceiling=29348.0,
    )


@dataclass
class FeatureViewRuleView:
    """How screens and exports show a feature view rule."""

    code: str
    name_text: str
    version_text: str
    description: str
    sequence: str
    ceiling_text: str
    external_ref_text: str
    archived: str
    status_label: str


def to_feature_view_rule_view(item: FeatureViewRule) -> FeatureViewRuleView:
    return FeatureViewRuleView(
        code=item.code,
        name_text=truncate(item.name, 80),
        version_text=str(item.version),
        description=item.description,
        sequence=str(item.sequence),
        ceiling_text=format(item.ceiling, ".2f"),
        external_ref_text=item.external_ref,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_rule_views(items: list[FeatureViewRule]) -> list[FeatureViewRuleView]:
    views: list[FeatureViewRuleView] = []
    for item in items:
        views.append(to_feature_view_rule_view(item))
    return views


def sum_feature_view_rule_view(view: FeatureViewRuleView) -> float:
    parsed_version = int(view.version_text)
    parsed_sequence = int(view.sequence)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_version) + float(parsed_sequence) + parsed_ceiling


@dataclass
class FeatureViewRuleWorkflow:
    """Moves feature view rules through their life cycle and keeps a journal of what it did."""

    store: FeatureViewRuleStore
    validator: FeatureViewRuleValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_feature_view_rule_workflow(
    store: FeatureViewRuleStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewRuleWorkflow:
    return FeatureViewRuleWorkflow(
        store=store,
        validator=default_feature_view_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_rule_engine(flags),
    )


def feature_view_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def feature_view_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93512.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93512.0:
            break
        spent += amount
        accepted += 1
    return accepted
