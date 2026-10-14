"""Purpose rules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeRuleStatus(StrEnum):
    """Where a purpose rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeRule:
    """A purpose rule. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    maximum: float
    sequence: int
    score: float
    updated_at: int
    owner_team: str
    model_id: str
    status: PurposeRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeRuleStatus) -> bool:
        match self.status:
            case PurposeRuleStatus.OPEN:
                match next_:
                    case PurposeRuleStatus.RESOLVED:
                        return True
                return False
            case PurposeRuleStatus.IN_REVIEW:
                match next_:
                    case PurposeRuleStatus.RESOLVED:
                        return True
                return False
            case PurposeRuleStatus.RESOLVED:
                match next_:
                    case PurposeRuleStatus.REOPENED:
                        return True
                return False
            case PurposeRuleStatus.REOPENED:
                match next_:
                    case PurposeRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'purpose rule'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) * self.score, 2)

    def copy(self) -> PurposeRule:
        return PurposeRule(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            maximum=self.maximum,
            sequence=self.sequence,
            score=self.score,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_purpose_rule(code: str, label: str) -> PurposeRule:
    """Starts a purpose rule in status open."""
    return PurposeRule(
        code=code,
        label=label,
        contact_email="",
        maximum=0.0,
        sequence=0,
        score=0.0,
        updated_at=0,
        owner_team="",
        model_id="",
        status=PurposeRuleStatus.OPEN,
    )


class PurposeRuleRule(Protocol):
    """A rule a purpose rule must pass. Check returns its problems, or none."""

    def check(self, item: PurposeRule) -> list[str]: ...


@dataclass
class PurposeRuleCodeLengthRule:
    max_length: int

    def check(self, item: PurposeRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeRuleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PurposeRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class PurposeRuleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PurposeRule) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeRuleCodePrefixRule:
    prefix: str

    def check(self, item: PurposeRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeRuleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeRule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeRuleRequiredOwnerTeamRule:
    message: str

    def check(self, item: PurposeRule) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeRuleValidator:
    """Runs every rule of a purpose rule."""

    rules: list[PurposeRuleRule]

    def validate(self, item: PurposeRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_rule_validator() -> PurposeRuleValidator:
    return PurposeRuleValidator(
        rules=[PurposeRuleCodeLengthRule(max_length=16), PurposeRuleAllowedLabelRule(allowed=["regional"]), PurposeRuleSequenceRangeRule(min=64, max=80), PurposeRuleCodePrefixRule(prefix="ACM"), PurposeRuleUpdatedAtRangeRule(min=32, max=3600), PurposeRuleRequiredOwnerTeamRule(message="purpose rule needs a value")],
    )


class PurposeRuleStore(Protocol):
    """Keeps purpose rules by code."""

    def find(self, code: str) -> PurposeRule | None: ...

    def save(self, item: PurposeRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeRule]: ...


@dataclass
class MemoryPurposeRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeRule]
    order: list[str]

    def find(self, code: str) -> PurposeRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeRule) -> None:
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

    def list(self) -> list[PurposeRule]:
        out: list[PurposeRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_rule_store() -> PurposeRuleStore:
    return MemoryPurposeRuleStore(items={}, order=[])


@dataclass
class CachedPurposeRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeRuleStore
    entries: dict[str, PurposeRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeRule]:
        return self.inner.list()


def new_cached_purpose_rule_store(inner: MemoryPurposeRuleStore, ttl: int, clock: Clock) -> PurposeRuleStore:
    return CachedPurposeRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeRuleQuery:
    """Selects purpose rules. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeRule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeRule]) -> list[PurposeRule]:
        matched: list[PurposeRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_rules(store: PurposeRuleStore, query: PurposeRuleQuery) -> list[PurposeRule]:
    return query.apply(store.list())


class PurposeRuleFactor(Protocol):
    """One step of the purpose rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeRule, value: float) -> float: ...


@dataclass
class MinimumPurposeRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PurposeRuleMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PurposeRule, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentPurposeRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPurposeRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PurposeRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPurposeRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPurposeRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PurposeRuleEngine:
    """Runs the purpose rule steps in order and keeps a trace of each."""

    steps: list[PurposeRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeRule) -> float:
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

    def evaluate_all(self, items: list[PurposeRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_rule_engine(flags: Registry) -> PurposeRuleEngine:
    return PurposeRuleEngine(
        steps=[MinimumPurposeRuleAdjuster(minimum=10.6), PurposeRuleMaximumOffsetAdjuster(weight=0.18), PercentPurposeRuleAdjuster(percent=5.8), OwnerTeamPurposeRuleAdjuster(factors={"west": 1.32, "north": 0.74, "south": 0.92}), FlaggedPurposeRuleAdjuster(flags=flags, flag="purpose-rule-manual", percent=-1.7), TieredPurposeRuleAdjuster(bounds=[589.0, 4153.0, 7577.0], rates=[0.84, 1.05, 0.81])],
        trace=[],
        floor=2.0,
        ceiling=44100.7,
    )


@dataclass
class PurposeRuleView:
    """How screens and exports show a purpose rule."""

    code_text: str
    label_text: str
    contact_email: str
    maximum_text: str
    sequence: str
    score: str
    updated_at: str
    owner_team: str
    model_id_text: str
    status_label: str


def to_purpose_rule_view(item: PurposeRule) -> PurposeRuleView:
    return PurposeRuleView(
        code_text=item.code,
        label_text=item.label,
        contact_email=truncate(item.contact_email, 40),
        maximum_text=format(item.maximum, ".2f"),
        sequence=str(item.sequence),
        score=format(item.score, ".2f"),
        updated_at=str(item.updated_at),
        owner_team=item.owner_team,
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_rule_views(items: list[PurposeRule]) -> list[PurposeRuleView]:
    views: list[PurposeRuleView] = []
    for item in items:
        views.append(to_purpose_rule_view(item))
    return views


def sum_purpose_rule_view(view: PurposeRuleView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_sequence = int(view.sequence)
    parsed_score = float(view.score)
    return parsed_maximum + float(parsed_sequence) + parsed_score


@dataclass
class PurposeRuleReport:
    """Totals of purpose rules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_purpose_rule_report(title: str, items: list[PurposeRule], clock: Clock) -> PurposeRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PurposeRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeRuleWorkflow:
    """Moves purpose rules through their life cycle and keeps a journal of what it did."""

    store: PurposeRuleStore
    validator: PurposeRuleValidator
    clock: Clock
    journal: list[str]
    engine: PurposeRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose rule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_purpose_rule_workflow(store: PurposeRuleStore, clock: Clock, flags: Registry) -> PurposeRuleWorkflow:
    return PurposeRuleWorkflow(
        store=store,
        validator=default_purpose_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_rule_engine(flags),
    )


def merge_purpose_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9381.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9381.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def purpose_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
