"""Tiered rule set groups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredRuleSetGroupStatus(StrEnum):
    """Where a tiered rule set group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredRuleSetGroup:
    """The record of a tiered rule set group and its current status."""

    code: str
    label: str
    active: bool
    sequence: int
    limit: int
    attempts: int
    feature_name: str
    status: TieredRuleSetGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetGroupStatus) -> bool:
        match self.status:
            case TieredRuleSetGroupStatus.OPEN:
                return next_ == TieredRuleSetGroupStatus.IN_REVIEW
            case TieredRuleSetGroupStatus.IN_REVIEW:
                return next_ == TieredRuleSetGroupStatus.RESOLVED
            case TieredRuleSetGroupStatus.RESOLVED:
                match next_:
                    case TieredRuleSetGroupStatus.REOPENED:
                        return True
                return False
            case TieredRuleSetGroupStatus.REOPENED:
                match next_:
                    case TieredRuleSetGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRuleSetGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.limit) * float(self.attempts), 2)

    def copy(self) -> TieredRuleSetGroup:
        return TieredRuleSetGroup(
            code=self.code,
            label=self.label,
            active=self.active,
            sequence=self.sequence,
            limit=self.limit,
            attempts=self.attempts,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_rule_set_group(code: str, label: str) -> TieredRuleSetGroup:
    """Starts a tiered rule set group in status open."""
    return TieredRuleSetGroup(
        code=code,
        label=label,
        active=False,
        sequence=0,
        limit=0,
        attempts=0,
        feature_name="",
        status=TieredRuleSetGroupStatus.OPEN,
    )


class TieredRuleSetGroupRule(Protocol):
    """A rule a tiered rule set group must pass. Check returns its problems, or none."""

    def check(self, item: TieredRuleSetGroup) -> list[str]: ...


@dataclass
class TieredRuleSetGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TieredRuleSetGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredRuleSetGroupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TieredRuleSetGroupLabelLengthRule:
    max_length: int

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRuleSetGroupCodePrefixRule:
    prefix: str

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredRuleSetGroupLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredRuleSetGroup) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TieredRuleSetGroupValidator:
    """Runs every rule of a tiered rule set group."""

    rules: list[TieredRuleSetGroupRule]

    def validate(self, item: TieredRuleSetGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRuleSetGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRuleSetGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rule_set_group_validator() -> TieredRuleSetGroupValidator:
    return TieredRuleSetGroupValidator(
        rules=[TieredRuleSetGroupAllowedCodeRule(allowed=["weighted", "primary", "regional"]), TieredRuleSetGroupAttemptsRangeRule(min=120, max=86400), TieredRuleSetGroupSequenceRangeRule(min=86400, max=86400), TieredRuleSetGroupLabelLengthRule(max_length=64), TieredRuleSetGroupCodePrefixRule(prefix="ACM"), TieredRuleSetGroupLimitRangeRule(min=3600, max=86400)],
    )


class TieredRuleSetGroupStore(Protocol):
    """Keeps tiered rule set groups by code."""

    def find(self, code: str) -> TieredRuleSetGroup | None: ...

    def save(self, item: TieredRuleSetGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRuleSetGroup]: ...


@dataclass
class MemoryTieredRuleSetGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRuleSetGroup]
    order: list[str]

    def find(self, code: str) -> TieredRuleSetGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRuleSetGroup) -> None:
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

    def list(self) -> list[TieredRuleSetGroup]:
        out: list[TieredRuleSetGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rule_set_group_store() -> TieredRuleSetGroupStore:
    return MemoryTieredRuleSetGroupStore(items={}, order=[])


@dataclass
class CachedTieredRuleSetGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRuleSetGroupStore
    entries: dict[str, TieredRuleSetGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRuleSetGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRuleSetGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRuleSetGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRuleSetGroup]:
        return self.inner.list()


def new_cached_tiered_rule_set_group_store(
    inner: MemoryTieredRuleSetGroupStore,
    ttl: int,
    clock: Clock,
) -> TieredRuleSetGroupStore:
    return CachedTieredRuleSetGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRuleSetGroupQuery:
    """Selects tiered rule set groups. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRuleSetGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRuleSetGroup]) -> list[TieredRuleSetGroup]:
        matched: list[TieredRuleSetGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rule_set_groups(
    store: TieredRuleSetGroupStore,
    query: TieredRuleSetGroupQuery,
) -> list[TieredRuleSetGroup]:
    return query.apply(store.list())


@dataclass
class TieredRuleSetGroupView:
    """How screens and exports show a tiered rule set group."""

    code_text: str
    label: str
    active_text: str
    sequence: str
    limit: str
    attempts: str
    feature_name: str
    status_label: str


def to_tiered_rule_set_group_view(item: TieredRuleSetGroup) -> TieredRuleSetGroupView:
    return TieredRuleSetGroupView(
        code_text=item.code,
        label=item.label,
        active_text=f"{item.active}",
        sequence=str(item.sequence),
        limit=str(item.limit),
        attempts=str(item.attempts),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rule_set_group_views(items: list[TieredRuleSetGroup]) -> list[TieredRuleSetGroupView]:
    views: list[TieredRuleSetGroupView] = []
    for item in items:
        views.append(to_tiered_rule_set_group_view(item))
    return views


def sum_tiered_rule_set_group_view(view: TieredRuleSetGroupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_limit = int(view.limit)
    parsed_attempts = int(view.attempts)
    return float(parsed_sequence) + float(parsed_limit) + float(parsed_attempts)


@dataclass
class TieredRuleSetGroupReport:
    """Totals of tiered rule set groups by label."""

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


def build_tiered_rule_set_group_report(
    title: str,
    items: list[TieredRuleSetGroup],
    clock: Clock,
) -> TieredRuleSetGroupReport:
    groups: dict[str, list[TieredRuleSetGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredRuleSetGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return TieredRuleSetGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_rule_set_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46797.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46797.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_rule_set_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_tiered_rule_set_group_code(code: str) -> str:
    """Puts a tiered rule set group code in its canonical TRSG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRSG-"):
        return clean
    return f"TRSG-{clean.replace(' ', '-')}"


def classify_tiered_rule_set_group(score: float) -> str:
    """Names the band a tiered rule set group score falls in."""
    if score < 23.6:
        return "critical"
    if score < 47.8:
        return "elevated"
    if score < 62.1:
        return "ok"
    return "low"
