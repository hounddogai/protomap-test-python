"""Access request rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestRuleStatus(StrEnum):
    """Where a access request rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestRule:
    """One access request rule, with what the planners need to act on it."""

    code: str
    label: str
    limit: int
    title: str
    timezone: str
    retries: int
    ceiling: float
    status: AccessRequestRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestRuleStatus) -> bool:
        match self.status:
            case AccessRequestRuleStatus.IDLE:
                return next_ == AccessRequestRuleStatus.WARMING or next_ == AccessRequestRuleStatus.READY
            case AccessRequestRuleStatus.WARMING:
                return next_ == AccessRequestRuleStatus.DRAINING
            case AccessRequestRuleStatus.READY:
                return next_ == AccessRequestRuleStatus.DRAINING
            case AccessRequestRuleStatus.DRAINING:
                return next_ == AccessRequestRuleStatus.STOPPED
        return False

    def move_to(self, next_: AccessRequestRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(self.ceiling + float(self.retries), 2)

    def copy(self) -> AccessRequestRule:
        return AccessRequestRule(
            code=self.code,
            label=self.label,
            limit=self.limit,
            title=self.title,
            timezone=self.timezone,
            retries=self.retries,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_rule(code: str, label: str) -> AccessRequestRule:
    """Starts a access request rule in status idle."""
    return AccessRequestRule(
        code=code,
        label=label,
        limit=0,
        title="",
        timezone="",
        retries=0,
        ceiling=0.0,
        status=AccessRequestRuleStatus.IDLE,
    )


class AccessRequestRuleRule(Protocol):
    """A rule a access request rule must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestRule) -> list[str]: ...


@dataclass
class AccessRequestRuleTimezoneLengthRule:
    max_length: int

    def check(self, item: AccessRequestRule) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestRuleRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestRuleRequiredTimezoneRule:
    message: str

    def check(self, item: AccessRequestRule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestRuleLimitRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestRule) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestRuleValidator:
    """Runs every rule of a access request rule."""

    rules: list[AccessRequestRuleRule]

    def validate(self, item: AccessRequestRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_rule_validator() -> AccessRequestRuleValidator:
    return AccessRequestRuleValidator(
        rules=[AccessRequestRuleTimezoneLengthRule(max_length=16), AccessRequestRuleRequiredLabelRule(message="access request rule needs this field"), AccessRequestRuleRequiredTimezoneRule(message="access request rule needs this field"), AccessRequestRuleLimitRangeRule(min=64, max=86400)],
    )


class AccessRequestRuleStore(Protocol):
    """Keeps access request rules by code."""

    def find(self, code: str) -> AccessRequestRule | None: ...

    def save(self, item: AccessRequestRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestRule]: ...


@dataclass
class MemoryAccessRequestRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestRule]
    order: list[str]

    def find(self, code: str) -> AccessRequestRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestRule) -> None:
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

    def list(self) -> list[AccessRequestRule]:
        out: list[AccessRequestRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_rule_store() -> AccessRequestRuleStore:
    return MemoryAccessRequestRuleStore(items={}, order=[])


@dataclass
class CachedAccessRequestRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestRuleStore
    entries: dict[str, AccessRequestRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestRule]:
        return self.inner.list()


def new_cached_access_request_rule_store(
    inner: MemoryAccessRequestRuleStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestRuleStore:
    return CachedAccessRequestRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AccessRequestRuleQuery:
    """Selects access request rules. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestRule]) -> list[AccessRequestRule]:
        matched: list[AccessRequestRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_rules(
    store: AccessRequestRuleStore,
    query: AccessRequestRuleQuery,
) -> list[AccessRequestRule]:
    return query.apply(store.list())


@dataclass
class AccessRequestRuleView:
    """How screens and exports show a access request rule."""

    code: str
    label_text: str
    limit: str
    title: str
    timezone_text: str
    retries: str
    ceiling: str
    status_label: str


def to_access_request_rule_view(item: AccessRequestRule) -> AccessRequestRuleView:
    return AccessRequestRuleView(
        code=truncate(item.code, 64),
        label_text=item.label,
        limit=str(item.limit),
        title=item.title,
        timezone_text=item.timezone,
        retries=str(item.retries),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_rule_views(items: list[AccessRequestRule]) -> list[AccessRequestRuleView]:
    views: list[AccessRequestRuleView] = []
    for item in items:
        views.append(to_access_request_rule_view(item))
    return views


def sum_access_request_rule_view(view: AccessRequestRuleView) -> float:
    parsed_limit = int(view.limit)
    parsed_retries = int(view.retries)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_limit) + float(parsed_retries) + parsed_ceiling


@dataclass
class AccessRequestRuleReport:
    """Totals of access request rules by label."""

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


def build_access_request_rule_report(
    title: str,
    items: list[AccessRequestRule],
    clock: Clock,
) -> AccessRequestRuleReport:
    groups: dict[str, list[AccessRequestRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return AccessRequestRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestRuleCoordinator:
    """Moves access request rules through their life cycle and keeps a journal of what it did."""

    store: AccessRequestRuleStore
    validator: AccessRequestRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_access_request_rule_coordinator(
    store: AccessRequestRuleStore,
    clock: Clock,
) -> AccessRequestRuleCoordinator:
    return AccessRequestRuleCoordinator(
        store=store,
        validator=default_access_request_rule_validator(),
        clock=clock,
        journal=[],
    )


def access_request_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def access_request_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_access_request_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
