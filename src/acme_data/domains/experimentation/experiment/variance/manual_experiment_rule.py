"""Manual experiment rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualExperimentRuleStatus(StrEnum):
    """Where a manual experiment rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualExperimentRule:
    """The record of a manual experiment rule and its current status."""

    code: str
    title: str
    duration_minutes: int
    accuracy: float
    window_days: int
    feature_name: str
    owner_team: str
    external_ref: str
    label: str
    reviewer: str
    status: ManualExperimentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExperimentRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualExperimentRuleStatus) -> bool:
        match self.status:
            case ManualExperimentRuleStatus.REQUESTED:
                return next_ == ManualExperimentRuleStatus.GRANTED or next_ == ManualExperimentRuleStatus.EXPIRED
            case ManualExperimentRuleStatus.GRANTED:
                return next_ == ManualExperimentRuleStatus.EXPIRED
            case ManualExperimentRuleStatus.REVOKED:
                match next_:
                    case ManualExperimentRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExperimentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual experiment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.window_days) * self.accuracy, 2)

    def copy(self) -> ManualExperimentRule:
        return ManualExperimentRule(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            window_days=self.window_days,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            label=self.label,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_experiment_rule(code: str, title: str) -> ManualExperimentRule:
    """Starts a manual experiment rule in status requested."""
    return ManualExperimentRule(
        code=code,
        title=title,
        duration_minutes=0,
        accuracy=0.0,
        window_days=0,
        feature_name="",
        owner_team="",
        external_ref="",
        label="",
        reviewer="",
        status=ManualExperimentRuleStatus.REQUESTED,
    )


class ManualExperimentRuleRule(Protocol):
    """A rule a manual experiment rule must pass. Check returns its problems, or none."""

    def check(self, item: ManualExperimentRule) -> list[str]: ...


@dataclass
class ManualExperimentRuleAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: ManualExperimentRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is above maximum"]
        return []


@dataclass
class ManualExperimentRuleRequiredTitleRule:
    message: str

    def check(self, item: ManualExperimentRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExperimentRuleTitleLengthRule:
    max_length: int

    def check(self, item: ManualExperimentRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExperimentRuleValidator:
    """Runs every rule of a manual experiment rule."""

    rules: list[ManualExperimentRuleRule]

    def validate(self, item: ManualExperimentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualExperimentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExperimentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_experiment_rule_validator() -> ManualExperimentRuleValidator:
    return ManualExperimentRuleValidator(
        rules=[ManualExperimentRuleAllowedReviewerRule(allowed=["tiered"]), ManualExperimentRuleRequiredTitleRule(message="manual experiment rule needs an entry"), ManualExperimentRuleTitleLengthRule(max_length=64)],
    )


class ManualExperimentRuleStore(Protocol):
    """Keeps manual experiment rules by code."""

    def find(self, code: str) -> ManualExperimentRule | None: ...

    def save(self, item: ManualExperimentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExperimentRule]: ...


@dataclass
class MemoryManualExperimentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExperimentRule]
    order: list[str]

    def find(self, code: str) -> ManualExperimentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExperimentRule) -> None:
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

    def list(self) -> list[ManualExperimentRule]:
        out: list[ManualExperimentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_experiment_rule_store() -> ManualExperimentRuleStore:
    return MemoryManualExperimentRuleStore(items={}, order=[])


@dataclass
class CachedManualExperimentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExperimentRuleStore
    entries: dict[str, ManualExperimentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExperimentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExperimentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExperimentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExperimentRule]:
        return self.inner.list()


def new_cached_manual_experiment_rule_store(
    inner: MemoryManualExperimentRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualExperimentRuleStore:
    return CachedManualExperimentRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExperimentRuleQuery:
    """Selects manual experiment rules. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExperimentRule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExperimentRule]) -> list[ManualExperimentRule]:
        matched: list[ManualExperimentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_experiment_rules(
    store: ManualExperimentRuleStore,
    query: ManualExperimentRuleQuery,
) -> list[ManualExperimentRule]:
    return query.apply(store.list())


class ManualExperimentRuleModifier(Protocol):
    """One step of the manual experiment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExperimentRule, value: float) -> float: ...


@dataclass
class CapManualExperimentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExperimentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualExperimentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExperimentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualExperimentRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExperimentRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualExperimentRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExperimentRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualExperimentRuleEngine:
    """Runs the manual experiment rule steps in order and keeps a trace of each."""

    steps: list[ManualExperimentRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualExperimentRule) -> float:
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

    def evaluate_all(self, items: list[ManualExperimentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_experiment_rule_engine() -> ManualExperimentRuleEngine:
    return ManualExperimentRuleEngine(
        steps=[CapManualExperimentRuleAdjuster(cap=30694.0), MinimumManualExperimentRuleAdjuster(minimum=29.3), RoundingManualExperimentRuleAdjuster(step=0.25), PercentManualExperimentRuleAdjuster(percent=-12.5)],
        trace=[],
        floor=2.8,
        ceiling=38122.7,
    )


@dataclass
class ManualExperimentRuleView:
    """How screens and exports show a manual experiment rule."""

    code: str
    title: str
    duration_minutes: str
    accuracy: str
    window_days: str
    feature_name_text: str
    owner_team_text: str
    external_ref: str
    label_text: str
    reviewer_text: str
    status_label: str


def to_manual_experiment_rule_view(item: ManualExperimentRule) -> ManualExperimentRuleView:
    return ManualExperimentRuleView(
        code=item.code,
        title=truncate(item.title, 80),
        duration_minutes=str(item.duration_minutes),
        accuracy=format(item.accuracy, ".2f"),
        window_days=str(item.window_days),
        feature_name_text=truncate(item.feature_name, 64),
        owner_team_text=item.owner_team,
        external_ref=truncate(item.external_ref, 80),
        label_text=item.label,
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_manual_experiment_rule_views(items: list[ManualExperimentRule]) -> list[ManualExperimentRuleView]:
    views: list[ManualExperimentRuleView] = []
    for item in items:
        views.append(to_manual_experiment_rule_view(item))
    return views


def sum_manual_experiment_rule_view(view: ManualExperimentRuleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_accuracy = float(view.accuracy)
    parsed_window_days = int(view.window_days)
    return float(parsed_duration_minutes) + parsed_accuracy + float(parsed_window_days)


@dataclass
class ManualExperimentRuleReport:
    """Totals of manual experiment rules by owner team."""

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


def build_manual_experiment_rule_report(
    title: str,
    items: list[ManualExperimentRule],
    clock: Clock,
) -> ManualExperimentRuleReport:
    groups: dict[str, list[ManualExperimentRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExperimentRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ManualExperimentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualExperimentRuleCoordinator:
    """Moves manual experiment rules through their life cycle and keeps a journal of what it did."""

    store: ManualExperimentRuleStore
    validator: ManualExperimentRuleValidator
    clock: Clock
    journal: list[str]
    engine: ManualExperimentRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExperimentRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExperimentRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment rule {code} not found")
        result = self.engine.price(item)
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


def new_manual_experiment_rule_coordinator(
    store: ManualExperimentRuleStore,
    clock: Clock,
) -> ManualExperimentRuleCoordinator:
    return ManualExperimentRuleCoordinator(
        store=store,
        validator=default_manual_experiment_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_experiment_rule_engine(),
    )


def manual_experiment_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_experiment_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def manual_experiment_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
