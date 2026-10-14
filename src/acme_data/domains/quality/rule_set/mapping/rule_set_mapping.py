"""Rule set mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetMappingStatus(StrEnum):
    """Where a rule set mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetMapping:
    """One rule set mapping, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    owner_team: str
    archived: bool
    reviewer: str
    feature_name: str
    threshold: float
    status: RuleSetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetMappingStatus) -> bool:
        match self.status:
            case RuleSetMappingStatus.PROPOSED:
                return next_ == RuleSetMappingStatus.APPROVED
            case RuleSetMappingStatus.APPROVED:
                match next_:
                    case RuleSetMappingStatus.WITHDRAWN:
                        return True
                return False
            case RuleSetMappingStatus.REJECTED:
                match next_:
                    case RuleSetMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rule set mapping'} {self.code}"

    def net_volume(self) -> float:
        return round(self.drift * self.threshold, 2)

    def copy(self) -> RuleSetMapping:
        return RuleSetMapping(
            code=self.code,
            title=self.title,
            drift=self.drift,
            owner_team=self.owner_team,
            archived=self.archived,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rule_set_mapping(code: str, title: str) -> RuleSetMapping:
    """Starts a rule set mapping in status proposed."""
    return RuleSetMapping(
        code=code,
        title=title,
        drift=0.0,
        owner_team="",
        archived=False,
        reviewer="",
        feature_name="",
        threshold=0.0,
        status=RuleSetMappingStatus.PROPOSED,
    )


class RuleSetMappingRule(Protocol):
    """A rule a rule set mapping must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetMapping) -> list[str]: ...


@dataclass
class RuleSetMappingReviewerLengthRule:
    max_length: int

    def check(self, item: RuleSetMapping) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetMapping) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetMappingCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetMappingValidator:
    """Runs every rule of a rule set mapping."""

    rules: list[RuleSetMappingRule]

    def validate(self, item: RuleSetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_mapping_validator() -> RuleSetMappingValidator:
    return RuleSetMappingValidator(
        rules=[RuleSetMappingReviewerLengthRule(max_length=80), RuleSetMappingThresholdRangeRule(min=1.8, max=4903.5), RuleSetMappingCodePrefixRule(prefix="X")],
    )


class RuleSetMappingStore(Protocol):
    """Keeps rule set mappings by code."""

    def find(self, code: str) -> RuleSetMapping | None: ...

    def save(self, item: RuleSetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetMapping]: ...


@dataclass
class MemoryRuleSetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetMapping]
    order: list[str]

    def find(self, code: str) -> RuleSetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetMapping) -> None:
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

    def list(self) -> list[RuleSetMapping]:
        out: list[RuleSetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_mapping_store() -> RuleSetMappingStore:
    return MemoryRuleSetMappingStore(items={}, order=[])


@dataclass
class CachedRuleSetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetMappingStore
    entries: dict[str, RuleSetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetMapping]:
        return self.inner.list()


def new_cached_rule_set_mapping_store(
    inner: MemoryRuleSetMappingStore,
    ttl: int,
    clock: Clock,
) -> RuleSetMappingStore:
    return CachedRuleSetMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetMappingQuery:
    """Selects rule set mappings. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetMapping) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetMapping]) -> list[RuleSetMapping]:
        matched: list[RuleSetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_mappings(store: RuleSetMappingStore, query: RuleSetMappingQuery) -> list[RuleSetMapping]:
    return query.apply(store.list())


class RuleSetMappingFactor(Protocol):
    """One step of the rule set mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetMapping, value: float) -> float: ...


@dataclass
class FlaggedRuleSetMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetMappingDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RuleSetMapping, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class OwnerTeamRuleSetMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RuleSetMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetMappingEngine:
    """Runs the rule set mapping steps in order and keeps a trace of each."""

    steps: list[RuleSetMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetMapping) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_mapping_engine(flags: Registry) -> RuleSetMappingEngine:
    return RuleSetMappingEngine(
        steps=[FlaggedRuleSetMappingAdjuster(flags=flags, flag="rule-set-mapping-adaptive", percent=1.4), RuleSetMappingDriftOffsetAdjuster(weight=0.44), OwnerTeamRuleSetMappingAdjuster(factors={"east": 1.26, "retail": 1.17, "north": 1.26})],
        trace=[],
        floor=3.6,
        ceiling=36938.7,
    )


@dataclass
class RuleSetMappingView:
    """How screens and exports show a rule set mapping."""

    code_text: str
    title: str
    drift: str
    owner_team_text: str
    archived: str
    reviewer: str
    feature_name_text: str
    threshold: str
    status_label: str


def to_rule_set_mapping_view(item: RuleSetMapping) -> RuleSetMappingView:
    return RuleSetMappingView(
        code_text=truncate(item.code, 80),
        title=item.title,
        drift=format(item.drift, ".2f"),
        owner_team_text=item.owner_team,
        archived=f"{item.archived}",
        reviewer=item.reviewer,
        feature_name_text=truncate(item.feature_name, 120),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_mapping_views(items: list[RuleSetMapping]) -> list[RuleSetMappingView]:
    views: list[RuleSetMappingView] = []
    for item in items:
        views.append(to_rule_set_mapping_view(item))
    return views


def sum_rule_set_mapping_view(view: RuleSetMappingView) -> float:
    parsed_drift = float(view.drift)
    parsed_threshold = float(view.threshold)
    return parsed_drift + parsed_threshold


@dataclass
class RuleSetMappingReport:
    """Totals of rule set mappings by owner team."""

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


def build_rule_set_mapping_report(title: str, items: list[RuleSetMapping], clock: Clock) -> RuleSetMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetMappingWorkflow:
    """Moves rule set mappings through their life cycle and keeps a journal of what it did."""

    store: RuleSetMappingStore
    validator: RuleSetMappingValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set mapping {code} not found")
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


def new_rule_set_mapping_workflow(
    store: RuleSetMappingStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetMappingWorkflow:
    return RuleSetMappingWorkflow(
        store=store,
        validator=default_rule_set_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_mapping_engine(flags),
    )


def merge_rule_set_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rule_set_mapping(score: float) -> str:
    """Names the band a rule set mapping score falls in."""
    if score < 76.1:
        return "medium"
    if score < 79.1:
        return "low"
    return "ok"


def rule_set_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91794.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91794.0:
            break
        spent += amount
        accepted += 1
    return accepted
