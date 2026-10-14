"""Rule set targets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetTargetStatus(StrEnum):
    """Where a rule set target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetTarget:
    """The record of a rule set target and its current status."""

    code: str
    title: str
    approved: bool
    description: str
    bytes_scanned: int
    dataset_id: str
    external_ref: str
    country: str
    status: RuleSetTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetTargetStatus) -> bool:
        match self.status:
            case RuleSetTargetStatus.NEW:
                match next_:
                    case RuleSetTargetStatus.QUEUED | RuleSetTargetStatus.DONE:
                        return True
                return False
            case RuleSetTargetStatus.QUEUED:
                return next_ == RuleSetTargetStatus.FAILED
            case RuleSetTargetStatus.RUNNING:
                return next_ == RuleSetTargetStatus.FAILED
            case RuleSetTargetStatus.DONE:
                return next_ == RuleSetTargetStatus.FAILED
        return False

    def move_to(self, next_: RuleSetTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> RuleSetTarget:
        return RuleSetTarget(
            code=self.code,
            title=self.title,
            approved=self.approved,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rule_set_target(code: str, title: str) -> RuleSetTarget:
    """Starts a rule set target in status new."""
    return RuleSetTarget(
        code=code,
        title=title,
        approved=False,
        description="",
        bytes_scanned=0,
        dataset_id="",
        external_ref="",
        country="",
        status=RuleSetTargetStatus.NEW,
    )


class RuleSetTargetRule(Protocol):
    """A rule a rule set target must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetTarget) -> list[str]: ...


@dataclass
class RuleSetTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: RuleSetTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetTargetDescriptionLengthRule:
    max_length: int

    def check(self, item: RuleSetTarget) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: RuleSetTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetTargetTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetTargetRequiredCodeRule:
    message: str

    def check(self, item: RuleSetTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetTargetValidator:
    """Runs every rule of a rule set target."""

    rules: list[RuleSetTargetRule]

    def validate(self, item: RuleSetTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_target_validator() -> RuleSetTargetValidator:
    return RuleSetTargetValidator(
        rules=[RuleSetTargetRequiredDatasetIdRule(message="rule set target needs a value"), RuleSetTargetDescriptionLengthRule(max_length=32), RuleSetTargetDatasetIdLengthRule(max_length=80), RuleSetTargetTitleLengthRule(max_length=80), RuleSetTargetRequiredCodeRule(message="rule set target needs a value")],
    )


class RuleSetTargetStore(Protocol):
    """Keeps rule set targets by code."""

    def find(self, code: str) -> RuleSetTarget | None: ...

    def save(self, item: RuleSetTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetTarget]: ...


@dataclass
class MemoryRuleSetTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetTarget]
    order: list[str]

    def find(self, code: str) -> RuleSetTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetTarget) -> None:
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

    def list(self) -> list[RuleSetTarget]:
        out: list[RuleSetTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_target_store() -> RuleSetTargetStore:
    return MemoryRuleSetTargetStore(items={}, order=[])


@dataclass
class CachedRuleSetTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetTargetStore
    entries: dict[str, RuleSetTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetTarget]:
        return self.inner.list()


def new_cached_rule_set_target_store(inner: MemoryRuleSetTargetStore, ttl: int, clock: Clock) -> RuleSetTargetStore:
    return CachedRuleSetTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetTargetQuery:
    """Selects rule set targets. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetTarget]) -> list[RuleSetTarget]:
        matched: list[RuleSetTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_targets(store: RuleSetTargetStore, query: RuleSetTargetQuery) -> list[RuleSetTarget]:
    return query.apply(store.list())


class RuleSetTargetStep(Protocol):
    """One step of the rule set target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetTarget, value: float) -> float: ...


@dataclass
class RoundingRuleSetTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryRuleSetTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RuleSetTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRuleSetTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetTargetEngine:
    """Runs the rule set target steps in order and keeps a trace of each."""

    steps: list[RuleSetTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetTarget) -> float:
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

    def evaluate_all(self, items: list[RuleSetTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_target_engine() -> RuleSetTargetEngine:
    return RuleSetTargetEngine(
        steps=[RoundingRuleSetTargetAdjuster(step=5.0), CountryRuleSetTargetAdjuster(factors={"east": 1.2, "online": 0.84, "retail": 1.19}), MinimumRuleSetTargetAdjuster(minimum=8.8)],
        trace=[],
        floor=3.9,
        ceiling=78261.6,
    )


@dataclass
class RuleSetTargetView:
    """How screens and exports show a rule set target."""

    code: str
    title: str
    approved_text: str
    description_text: str
    bytes_scanned: str
    dataset_id_text: str
    external_ref: str
    country_text: str
    status_label: str


def to_rule_set_target_view(item: RuleSetTarget) -> RuleSetTargetView:
    return RuleSetTargetView(
        code=truncate(item.code, 40),
        title=item.title,
        approved_text=f"{item.approved}",
        description_text=truncate(item.description, 40),
        bytes_scanned=str(item.bytes_scanned),
        dataset_id_text=item.dataset_id,
        external_ref=truncate(item.external_ref, 80),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_target_views(items: list[RuleSetTarget]) -> list[RuleSetTargetView]:
    views: list[RuleSetTargetView] = []
    for item in items:
        views.append(to_rule_set_target_view(item))
    return views


def sum_rule_set_target_view(view: RuleSetTargetView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class RuleSetTargetReport:
    """Totals of rule set targets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rule_set_target_report(title: str, items: list[RuleSetTarget], clock: Clock) -> RuleSetTargetReport:
    groups: dict[str, list[RuleSetTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RuleSetTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetTargetCoordinator:
    """Moves rule set targets through their life cycle and keeps a journal of what it did."""

    store: RuleSetTargetStore
    validator: RuleSetTargetValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set target {code} not found")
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


def new_rule_set_target_coordinator(store: RuleSetTargetStore, clock: Clock) -> RuleSetTargetCoordinator:
    return RuleSetTargetCoordinator(
        store=store,
        validator=default_rule_set_target_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_target_engine(),
    )


def classify_rule_set_target(score: float) -> str:
    """Names the band a rule set target score falls in."""
    if score < 2.4:
        return "ok"
    if score < 35.1:
        return "medium"
    if score < 56.7:
        return "watch"
    return "low"


def normalize_rule_set_target_code(code: str) -> str:
    """Puts a rule set target code in its canonical RST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RST-"):
        return clean
    return f"RST-{clean.replace(' ', '-')}"
