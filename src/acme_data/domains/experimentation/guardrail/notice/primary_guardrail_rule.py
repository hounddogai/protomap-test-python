"""Primary guardrail rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryGuardrailRuleStatus(StrEnum):
    """Where a primary guardrail rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryGuardrailRule:
    """The record of a primary guardrail rule and its current status."""

    code: str
    label: str
    version: int
    margin: float
    weight: float
    minimum: float
    status: PrimaryGuardrailRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGuardrailRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryGuardrailRuleStatus) -> bool:
        match self.status:
            case PrimaryGuardrailRuleStatus.PROPOSED:
                return next_ == PrimaryGuardrailRuleStatus.REJECTED or next_ == PrimaryGuardrailRuleStatus.WITHDRAWN
            case PrimaryGuardrailRuleStatus.APPROVED:
                match next_:
                    case PrimaryGuardrailRuleStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryGuardrailRuleStatus.REJECTED:
                return next_ == PrimaryGuardrailRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryGuardrailRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary guardrail rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(self.weight - self.minimum, 2)

    def copy(self) -> PrimaryGuardrailRule:
        return PrimaryGuardrailRule(
            code=self.code,
            label=self.label,
            version=self.version,
            margin=self.margin,
            weight=self.weight,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_guardrail_rule(code: str, label: str) -> PrimaryGuardrailRule:
    """Starts a primary guardrail rule in status proposed."""
    return PrimaryGuardrailRule(
        code=code,
        label=label,
        version=0,
        margin=0.0,
        weight=0.0,
        minimum=0.0,
        status=PrimaryGuardrailRuleStatus.PROPOSED,
    )


class PrimaryGuardrailRuleRule(Protocol):
    """A rule a primary guardrail rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGuardrailRule) -> list[str]: ...


@dataclass
class PrimaryGuardrailRuleVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryGuardrailRule) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryGuardrailRuleRequiredLabelRule:
    message: str

    def check(self, item: PrimaryGuardrailRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGuardrailRuleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryGuardrailRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGuardrailRuleLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryGuardrailRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGuardrailRuleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryGuardrailRule) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryGuardrailRuleValidator:
    """Runs every rule of a primary guardrail rule."""

    rules: list[PrimaryGuardrailRuleRule]

    def validate(self, item: PrimaryGuardrailRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryGuardrailRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGuardrailRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_guardrail_rule_validator() -> PrimaryGuardrailRuleValidator:
    return PrimaryGuardrailRuleValidator(
        rules=[PrimaryGuardrailRuleVersionRangeRule(min=64, max=120), PrimaryGuardrailRuleRequiredLabelRule(message="primary guardrail rule needs a value"), PrimaryGuardrailRuleRequiredCodeRule(message="primary guardrail rule needs this field"), PrimaryGuardrailRuleLabelLengthRule(max_length=120), PrimaryGuardrailRuleMinimumRangeRule(min=3.7, max=4830.3)],
    )


class PrimaryGuardrailRuleStore(Protocol):
    """Keeps primary guardrail rules by code."""

    def find(self, code: str) -> PrimaryGuardrailRule | None: ...

    def save(self, item: PrimaryGuardrailRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryGuardrailRule]: ...


@dataclass
class MemoryPrimaryGuardrailRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryGuardrailRule]
    order: list[str]

    def find(self, code: str) -> PrimaryGuardrailRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryGuardrailRule) -> None:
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

    def list(self) -> list[PrimaryGuardrailRule]:
        out: list[PrimaryGuardrailRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_guardrail_rule_store() -> PrimaryGuardrailRuleStore:
    return MemoryPrimaryGuardrailRuleStore(items={}, order=[])


@dataclass
class CachedPrimaryGuardrailRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryGuardrailRuleStore
    entries: dict[str, PrimaryGuardrailRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryGuardrailRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryGuardrailRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryGuardrailRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryGuardrailRule]:
        return self.inner.list()


def new_cached_primary_guardrail_rule_store(
    inner: MemoryPrimaryGuardrailRuleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryGuardrailRuleStore:
    return CachedPrimaryGuardrailRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryGuardrailRuleQuery:
    """Selects primary guardrail rules. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryGuardrailRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryGuardrailRule]) -> list[PrimaryGuardrailRule]:
        matched: list[PrimaryGuardrailRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_guardrail_rules(
    store: PrimaryGuardrailRuleStore,
    query: PrimaryGuardrailRuleQuery,
) -> list[PrimaryGuardrailRule]:
    return query.apply(store.list())


@dataclass
class PrimaryGuardrailRuleView:
    """How screens and exports show a primary guardrail rule."""

    code: str
    label: str
    version_text: str
    margin: str
    weight: str
    minimum: str
    status_label: str


def to_primary_guardrail_rule_view(item: PrimaryGuardrailRule) -> PrimaryGuardrailRuleView:
    return PrimaryGuardrailRuleView(
        code=item.code,
        label=truncate(item.label, 120),
        version_text=str(item.version),
        margin=format(item.margin, ".2f"),
        weight=format(item.weight, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_guardrail_rule_views(items: list[PrimaryGuardrailRule]) -> list[PrimaryGuardrailRuleView]:
    views: list[PrimaryGuardrailRuleView] = []
    for item in items:
        views.append(to_primary_guardrail_rule_view(item))
    return views


def sum_primary_guardrail_rule_view(view: PrimaryGuardrailRuleView) -> float:
    parsed_version = int(view.version_text)
    parsed_margin = float(view.margin)
    parsed_weight = float(view.weight)
    return float(parsed_version) + parsed_margin + parsed_weight


@dataclass
class PrimaryGuardrailRuleReport:
    """Totals of primary guardrail rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_guardrail_rule_report(
    title: str,
    items: list[PrimaryGuardrailRule],
    clock: Clock,
) -> PrimaryGuardrailRuleReport:
    groups: dict[str, list[PrimaryGuardrailRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryGuardrailRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return PrimaryGuardrailRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryGuardrailRuleWorkflow:
    """Moves primary guardrail rules through their life cycle and keeps a journal of what it did."""

    store: PrimaryGuardrailRuleStore
    validator: PrimaryGuardrailRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary guardrail rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryGuardrailRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary guardrail rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryGuardrailRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_primary_guardrail_rule_workflow(
    store: PrimaryGuardrailRuleStore,
    clock: Clock,
) -> PrimaryGuardrailRuleWorkflow:
    return PrimaryGuardrailRuleWorkflow(
        store=store,
        validator=default_primary_guardrail_rule_validator(),
        clock=clock,
        journal=[],
    )


def primary_guardrail_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3611.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3611.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_guardrail_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
