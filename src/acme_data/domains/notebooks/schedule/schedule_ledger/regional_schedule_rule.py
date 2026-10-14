"""Regional schedule rules: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.entry.notebook_cycle import NotebookCycle, notebook_cycle_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalScheduleRuleStatus(StrEnum):
    """Where a regional schedule rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalScheduleRule:
    """A regional schedule rule as the schedule team keeps it."""

    code: str
    label: str
    dataset_id: str
    window_days: int
    weight: float
    created_at: int
    status: RegionalScheduleRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalScheduleRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalScheduleRuleStatus) -> bool:
        match self.status:
            case RegionalScheduleRuleStatus.OPEN:
                match next_:
                    case RegionalScheduleRuleStatus.RESOLVED:
                        return True
                return False
            case RegionalScheduleRuleStatus.IN_REVIEW:
                match next_:
                    case RegionalScheduleRuleStatus.RESOLVED | RegionalScheduleRuleStatus.REOPENED:
                        return True
                return False
            case RegionalScheduleRuleStatus.RESOLVED:
                match next_:
                    case RegionalScheduleRuleStatus.REOPENED:
                        return True
                return False
            case RegionalScheduleRuleStatus.REOPENED:
                return next_ == RegionalScheduleRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalScheduleRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional schedule rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.weight - float(self.created_at), 2)

    def copy(self) -> RegionalScheduleRule:
        return RegionalScheduleRule(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            weight=self.weight,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_schedule_rule(code: str, label: str) -> RegionalScheduleRule:
    """Starts a regional schedule rule in status open."""
    return RegionalScheduleRule(
        code=code,
        label=label,
        dataset_id="",
        window_days=0,
        weight=0.0,
        created_at=0,
        status=RegionalScheduleRuleStatus.OPEN,
    )


class RegionalScheduleRuleRule(Protocol):
    """A rule a regional schedule rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalScheduleRule) -> list[str]: ...


@dataclass
class RegionalScheduleRuleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalScheduleRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalScheduleRuleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalScheduleRule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalScheduleRuleRequiredCodeRule:
    message: str

    def check(self, item: RegionalScheduleRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalScheduleRuleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalScheduleRule) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RegionalScheduleRuleCodePrefixRule:
    prefix: str

    def check(self, item: RegionalScheduleRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalScheduleRuleValidator:
    """Runs every rule of a regional schedule rule."""

    rules: list[RegionalScheduleRuleRule]

    def validate(self, item: RegionalScheduleRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalScheduleRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalScheduleRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_schedule_rule_validator() -> RegionalScheduleRuleValidator:
    return RegionalScheduleRuleValidator(
        rules=[RegionalScheduleRuleLabelLengthRule(max_length=120), RegionalScheduleRuleWindowDaysRangeRule(min=64, max=255), RegionalScheduleRuleRequiredCodeRule(message="regional schedule rule needs an entry"), RegionalScheduleRuleCreatedAtRangeRule(min=255, max=1000), RegionalScheduleRuleCodePrefixRule(prefix="X")],
    )


class RegionalScheduleRuleStore(Protocol):
    """Keeps regional schedule rules by code."""

    def find(self, code: str) -> RegionalScheduleRule | None: ...

    def save(self, item: RegionalScheduleRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalScheduleRule]: ...


@dataclass
class MemoryRegionalScheduleRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalScheduleRule]
    order: list[str]

    def find(self, code: str) -> RegionalScheduleRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalScheduleRule) -> None:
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

    def list(self) -> list[RegionalScheduleRule]:
        out: list[RegionalScheduleRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_schedule_rule_store() -> RegionalScheduleRuleStore:
    return MemoryRegionalScheduleRuleStore(items={}, order=[])


@dataclass
class CachedRegionalScheduleRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalScheduleRuleStore
    entries: dict[str, RegionalScheduleRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalScheduleRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalScheduleRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalScheduleRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalScheduleRule]:
        return self.inner.list()


def new_cached_regional_schedule_rule_store(
    inner: MemoryRegionalScheduleRuleStore,
    ttl: int,
    clock: Clock,
) -> RegionalScheduleRuleStore:
    return CachedRegionalScheduleRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalScheduleRuleQuery:
    """Selects regional schedule rules. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalScheduleRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalScheduleRule]) -> list[RegionalScheduleRule]:
        matched: list[RegionalScheduleRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_schedule_rules(
    store: RegionalScheduleRuleStore,
    query: RegionalScheduleRuleQuery,
) -> list[RegionalScheduleRule]:
    return query.apply(store.list())


@dataclass
class RegionalScheduleRuleView:
    """How screens and exports show a regional schedule rule."""

    code_text: str
    label: str
    dataset_id_text: str
    window_days: str
    weight_text: str
    created_at: str
    status_label: str


def to_regional_schedule_rule_view(item: RegionalScheduleRule) -> RegionalScheduleRuleView:
    return RegionalScheduleRuleView(
        code_text=item.code,
        label=truncate(item.label, 64),
        dataset_id_text=truncate(item.dataset_id, 64),
        window_days=str(item.window_days),
        weight_text=format(item.weight, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_schedule_rule_views(items: list[RegionalScheduleRule]) -> list[RegionalScheduleRuleView]:
    views: list[RegionalScheduleRuleView] = []
    for item in items:
        views.append(to_regional_schedule_rule_view(item))
    return views


def sum_regional_schedule_rule_view(view: RegionalScheduleRuleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_weight = float(view.weight_text)
    parsed_created_at = int(view.created_at)
    return float(parsed_window_days) + parsed_weight + float(parsed_created_at)


@dataclass
class RegionalScheduleRuleReport:
    """Totals of regional schedule rules by label."""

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


def build_regional_schedule_rule_report(
    title: str,
    items: list[RegionalScheduleRule],
    clock: Clock,
) -> RegionalScheduleRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalScheduleRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalScheduleRuleDesk:
    """Moves regional schedule rules through their life cycle and keeps a journal of what it did."""

    store: RegionalScheduleRuleStore
    validator: RegionalScheduleRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional schedule rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalScheduleRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional schedule rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalScheduleRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_regional_schedule_rule_desk(store: RegionalScheduleRuleStore, clock: Clock) -> RegionalScheduleRuleDesk:
    return RegionalScheduleRuleDesk(
        store=store,
        validator=default_regional_schedule_rule_validator(),
        clock=clock,
        journal=[],
    )


def regional_schedule_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_schedule_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93598.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93598.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_schedule_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_notebook_cycles_for_rule(items: list[NotebookCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_regional_schedule_rules_from_cycle(items: list[NotebookCycle]) -> list[RegionalScheduleRule]:
    out: list[RegionalScheduleRule] = []
    for item in items:
        derived = new_regional_schedule_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_regional_schedule_rule(item: RegionalScheduleRule) -> float:
    return notebook_cycle_weight(7, True)
