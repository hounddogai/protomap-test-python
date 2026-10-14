"""Manual profile rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualProfileRuleStatus(StrEnum):
    """Where a manual profile rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualProfileRule:
    """A manual profile rule as the profile team keeps it."""

    code: str
    title: str
    segment: str
    margin: float
    locale: str
    pinned: bool
    status: ManualProfileRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualProfileRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualProfileRuleStatus) -> bool:
        match self.status:
            case ManualProfileRuleStatus.DRAFT:
                match next_:
                    case ManualProfileRuleStatus.ACTIVE | ManualProfileRuleStatus.CLOSED:
                        return True
                return False
            case ManualProfileRuleStatus.PENDING:
                match next_:
                    case ManualProfileRuleStatus.ACTIVE | ManualProfileRuleStatus.SUSPENDED:
                        return True
                return False
            case ManualProfileRuleStatus.ACTIVE:
                match next_:
                    case ManualProfileRuleStatus.SUSPENDED | ManualProfileRuleStatus.CLOSED:
                        return True
                return False
            case ManualProfileRuleStatus.SUSPENDED:
                match next_:
                    case ManualProfileRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualProfileRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual profile rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> ManualProfileRule:
        return ManualProfileRule(
            code=self.code,
            title=self.title,
            segment=self.segment,
            margin=self.margin,
            locale=self.locale,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_profile_rule(code: str, title: str) -> ManualProfileRule:
    """Starts a manual profile rule in status draft."""
    return ManualProfileRule(
        code=code,
        title=title,
        segment="",
        margin=0.0,
        locale="",
        pinned=False,
        status=ManualProfileRuleStatus.DRAFT,
    )


class ManualProfileRuleRule(Protocol):
    """A rule a manual profile rule must pass. Check returns its problems, or none."""

    def check(self, item: ManualProfileRule) -> list[str]: ...


@dataclass
class ManualProfileRuleRequiredCodeRule:
    message: str

    def check(self, item: ManualProfileRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileRuleCodeLengthRule:
    max_length: int

    def check(self, item: ManualProfileRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualProfileRuleTitleLengthRule:
    max_length: int

    def check(self, item: ManualProfileRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualProfileRuleRequiredLocaleRule:
    message: str

    def check(self, item: ManualProfileRule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileRuleRequiredSegmentRule:
    message: str

    def check(self, item: ManualProfileRule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileRuleRequiredTitleRule:
    message: str

    def check(self, item: ManualProfileRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileRuleValidator:
    """Runs every rule of a manual profile rule."""

    rules: list[ManualProfileRuleRule]

    def validate(self, item: ManualProfileRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualProfileRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualProfileRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_profile_rule_validator() -> ManualProfileRuleValidator:
    return ManualProfileRuleValidator(
        rules=[ManualProfileRuleRequiredCodeRule(message="manual profile rule needs an entry"), ManualProfileRuleCodeLengthRule(max_length=16), ManualProfileRuleTitleLengthRule(max_length=16), ManualProfileRuleRequiredLocaleRule(message="manual profile rule needs a value"), ManualProfileRuleRequiredSegmentRule(message="manual profile rule needs a value"), ManualProfileRuleRequiredTitleRule(message="manual profile rule needs this field")],
    )


class ManualProfileRuleStore(Protocol):
    """Keeps manual profile rules by code."""

    def find(self, code: str) -> ManualProfileRule | None: ...

    def save(self, item: ManualProfileRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualProfileRule]: ...


@dataclass
class MemoryManualProfileRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualProfileRule]
    order: list[str]

    def find(self, code: str) -> ManualProfileRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualProfileRule) -> None:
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

    def list(self) -> list[ManualProfileRule]:
        out: list[ManualProfileRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_profile_rule_store() -> ManualProfileRuleStore:
    return MemoryManualProfileRuleStore(items={}, order=[])


@dataclass
class CachedManualProfileRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualProfileRuleStore
    entries: dict[str, ManualProfileRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualProfileRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualProfileRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualProfileRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualProfileRule]:
        return self.inner.list()


def new_cached_manual_profile_rule_store(
    inner: MemoryManualProfileRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualProfileRuleStore:
    return CachedManualProfileRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualProfileRuleQuery:
    """Selects manual profile rules. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualProfileRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualProfileRule]) -> list[ManualProfileRule]:
        matched: list[ManualProfileRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_profile_rules(
    store: ManualProfileRuleStore,
    query: ManualProfileRuleQuery,
) -> list[ManualProfileRule]:
    return query.apply(store.list())


@dataclass
class ManualProfileRuleView:
    """How screens and exports show a manual profile rule."""

    code: str
    title: str
    segment_text: str
    margin: str
    locale: str
    pinned: str
    status_label: str


def to_manual_profile_rule_view(item: ManualProfileRule) -> ManualProfileRuleView:
    return ManualProfileRuleView(
        code=item.code,
        title=item.title,
        segment_text=item.segment,
        margin=format(item.margin, ".2f"),
        locale=truncate(item.locale, 40),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_profile_rule_views(items: list[ManualProfileRule]) -> list[ManualProfileRuleView]:
    views: list[ManualProfileRuleView] = []
    for item in items:
        views.append(to_manual_profile_rule_view(item))
    return views


def sum_manual_profile_rule_view(view: ManualProfileRuleView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class ManualProfileRuleReport:
    """Totals of manual profile rules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_manual_profile_rule_report(
    title: str,
    items: list[ManualProfileRule],
    clock: Clock,
) -> ManualProfileRuleReport:
    groups: dict[str, list[ManualProfileRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualProfileRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualProfileRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualProfileRuleCoordinator:
    """Moves manual profile rules through their life cycle and keeps a journal of what it did."""

    store: ManualProfileRuleStore
    validator: ManualProfileRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual profile rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualProfileRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual profile rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualProfileRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_manual_profile_rule_coordinator(
    store: ManualProfileRuleStore,
    clock: Clock,
) -> ManualProfileRuleCoordinator:
    return ManualProfileRuleCoordinator(
        store=store,
        validator=default_manual_profile_rule_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_profile_rule(score: float) -> str:
    """Names the band a manual profile rule score falls in."""
    if score < 13.1:
        return "watch"
    if score < 88.7:
        return "medium"
    return "critical"


def probe_manual_profile_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-profile-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
