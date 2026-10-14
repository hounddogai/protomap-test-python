"""Rule set entries: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetEntryStatus(StrEnum):
    """Where a rule set entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetEntry:
    """A rule set entry as the rule set team keeps it."""

    code: str
    title: str
    retries: int
    attempts: int
    visible: bool
    score: float
    feature_name: str
    region: str
    row_count: int
    minimum: float
    checksum: str
    status: RuleSetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetEntryStatus) -> bool:
        match self.status:
            case RuleSetEntryStatus.PROPOSED:
                match next_:
                    case RuleSetEntryStatus.APPROVED | RuleSetEntryStatus.WITHDRAWN:
                        return True
                return False
            case RuleSetEntryStatus.APPROVED:
                return next_ == RuleSetEntryStatus.WITHDRAWN
            case RuleSetEntryStatus.REJECTED:
                return next_ == RuleSetEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: RuleSetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.retries) - self.score, 2)

    def copy(self) -> RuleSetEntry:
        return RuleSetEntry(
            code=self.code,
            title=self.title,
            retries=self.retries,
            attempts=self.attempts,
            visible=self.visible,
            score=self.score,
            feature_name=self.feature_name,
            region=self.region,
            row_count=self.row_count,
            minimum=self.minimum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rule_set_entry(code: str, title: str) -> RuleSetEntry:
    """Starts a rule set entry in status proposed."""
    return RuleSetEntry(
        code=code,
        title=title,
        retries=0,
        attempts=0,
        visible=False,
        score=0.0,
        feature_name="",
        region="",
        row_count=0,
        minimum=0.0,
        checksum="",
        status=RuleSetEntryStatus.PROPOSED,
    )


class RuleSetEntryRule(Protocol):
    """A rule a rule set entry must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetEntry) -> list[str]: ...


@dataclass
class RuleSetEntryRequiredTitleRule:
    message: str

    def check(self, item: RuleSetEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetEntryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetEntry) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetEntryVisibleGuardRule:
    limit: int

    def check(self, item: RuleSetEntry) -> list[str]:
        if item.visible and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while visible"]
        return []


@dataclass
class RuleSetEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RuleSetEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class RuleSetEntryRegionLengthRule:
    max_length: int

    def check(self, item: RuleSetEntry) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetEntryValidator:
    """Runs every rule of a rule set entry."""

    rules: list[RuleSetEntryRule]

    def validate(self, item: RuleSetEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_entry_validator() -> RuleSetEntryValidator:
    return RuleSetEntryValidator(
        rules=[RuleSetEntryRequiredTitleRule(message="rule set entry needs this field"), RuleSetEntryAttemptsRangeRule(min=120, max=86400), RuleSetEntryVisibleGuardRule(limit=32), RuleSetEntryAllowedTitleRule(allowed=[]), RuleSetEntryRegionLengthRule(max_length=64)],
    )


class RuleSetEntryStore(Protocol):
    """Keeps rule set entries by code."""

    def find(self, code: str) -> RuleSetEntry | None: ...

    def save(self, item: RuleSetEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetEntry]: ...


@dataclass
class MemoryRuleSetEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetEntry]
    order: list[str]

    def find(self, code: str) -> RuleSetEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetEntry) -> None:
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

    def list(self) -> list[RuleSetEntry]:
        out: list[RuleSetEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_entry_store() -> RuleSetEntryStore:
    return MemoryRuleSetEntryStore(items={}, order=[])


@dataclass
class CachedRuleSetEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetEntryStore
    entries: dict[str, RuleSetEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetEntry]:
        return self.inner.list()


def new_cached_rule_set_entry_store(inner: MemoryRuleSetEntryStore, ttl: int, clock: Clock) -> RuleSetEntryStore:
    return CachedRuleSetEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetEntryQuery:
    """Selects rule set entries. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetEntry]) -> list[RuleSetEntry]:
        matched: list[RuleSetEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_entries(store: RuleSetEntryStore, query: RuleSetEntryQuery) -> list[RuleSetEntry]:
    return query.apply(store.list())


@dataclass
class RuleSetEntryView:
    """How screens and exports show a rule set entry."""

    code_text: str
    title: str
    retries: str
    attempts: str
    visible_text: str
    score_text: str
    feature_name_text: str
    region_text: str
    row_count_text: str
    minimum: str
    checksum: str
    status_label: str


def to_rule_set_entry_view(item: RuleSetEntry) -> RuleSetEntryView:
    return RuleSetEntryView(
        code_text=item.code,
        title=item.title,
        retries=str(item.retries),
        attempts=str(item.attempts),
        visible_text=f"{item.visible}",
        score_text=format(item.score, ".2f"),
        feature_name_text=item.feature_name,
        region_text=item.region,
        row_count_text=str(item.row_count),
        minimum=format(item.minimum, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_entry_views(items: list[RuleSetEntry]) -> list[RuleSetEntryView]:
    views: list[RuleSetEntryView] = []
    for item in items:
        views.append(to_rule_set_entry_view(item))
    return views


def sum_rule_set_entry_view(view: RuleSetEntryView) -> float:
    parsed_retries = int(view.retries)
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score_text)
    return float(parsed_retries) + float(parsed_attempts) + parsed_score


@dataclass
class RuleSetEntryReport:
    """Totals of rule set entries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rule_set_entry_report(title: str, items: list[RuleSetEntry], clock: Clock) -> RuleSetEntryReport:
    groups: dict[str, list[RuleSetEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RuleSetEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetEntryManager:
    """Moves rule set entries through their life cycle and keeps a journal of what it did."""

    store: RuleSetEntryStore
    validator: RuleSetEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rule_set_entry_manager(store: RuleSetEntryStore, clock: Clock) -> RuleSetEntryManager:
    return RuleSetEntryManager(store=store, validator=default_rule_set_entry_validator(), clock=clock, journal=[])


def rule_set_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def rule_set_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
