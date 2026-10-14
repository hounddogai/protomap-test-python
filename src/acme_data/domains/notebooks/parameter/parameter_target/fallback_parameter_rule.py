"""Fallback parameter rules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackParameterRuleStatus(StrEnum):
    """Where a fallback parameter rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackParameterRule:
    """A fallback parameter rule. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    unit: str
    partition: str
    attempts: int
    notes: str
    feature_name: str
    window_days: int
    null_ratio: float
    archived: bool
    status: FallbackParameterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterRuleStatus) -> bool:
        match self.status:
            case FallbackParameterRuleStatus.OPEN:
                return next_ == FallbackParameterRuleStatus.IN_REVIEW or next_ == FallbackParameterRuleStatus.ARCHIVED
            case FallbackParameterRuleStatus.IN_REVIEW:
                return next_ == FallbackParameterRuleStatus.RESOLVED
            case FallbackParameterRuleStatus.RESOLVED:
                match next_:
                    case FallbackParameterRuleStatus.REOPENED | FallbackParameterRuleStatus.ARCHIVED:
                        return True
                return False
            case FallbackParameterRuleStatus.REOPENED:
                return next_ == FallbackParameterRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackParameterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.null_ratio - float(self.window_days), 2)

    def copy(self) -> FallbackParameterRule:
        return FallbackParameterRule(
            code=self.code,
            label=self.label,
            tags=self.tags,
            unit=self.unit,
            partition=self.partition,
            attempts=self.attempts,
            notes=self.notes,
            feature_name=self.feature_name,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_parameter_rule(code: str, label: str) -> FallbackParameterRule:
    """Starts a fallback parameter rule in status open."""
    return FallbackParameterRule(
        code=code,
        label=label,
        tags=[],
        unit="",
        partition="",
        attempts=0,
        notes="",
        feature_name="",
        window_days=0,
        null_ratio=0.0,
        archived=False,
        status=FallbackParameterRuleStatus.OPEN,
    )


class FallbackParameterRuleRule(Protocol):
    """A rule a fallback parameter rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterRule) -> list[str]: ...


@dataclass
class FallbackParameterRuleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackParameterRule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackParameterRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackParameterRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterRuleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterRule) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackParameterRuleValidator:
    """Runs every rule of a fallback parameter rule."""

    rules: list[FallbackParameterRuleRule]

    def validate(self, item: FallbackParameterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_rule_validator() -> FallbackParameterRuleValidator:
    return FallbackParameterRuleValidator(
        rules=[FallbackParameterRuleTagsLimitRule(max_count=1000, banned=["legacy"]), FallbackParameterRuleCodeLengthRule(max_length=1000), FallbackParameterRuleNullRatioRangeRule(min=8.5, max=1451.5)],
    )


class FallbackParameterRuleStore(Protocol):
    """Keeps fallback parameter rules by code."""

    def find(self, code: str) -> FallbackParameterRule | None: ...

    def save(self, item: FallbackParameterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterRule]: ...


@dataclass
class MemoryFallbackParameterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterRule]
    order: list[str]

    def find(self, code: str) -> FallbackParameterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterRule) -> None:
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

    def list(self) -> list[FallbackParameterRule]:
        out: list[FallbackParameterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_rule_store() -> FallbackParameterRuleStore:
    return MemoryFallbackParameterRuleStore(items={}, order=[])


@dataclass
class CachedFallbackParameterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterRuleStore
    entries: dict[str, FallbackParameterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterRule]:
        return self.inner.list()


def new_cached_fallback_parameter_rule_store(
    inner: MemoryFallbackParameterRuleStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterRuleStore:
    return CachedFallbackParameterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterRuleQuery:
    """Selects fallback parameter rules. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterRule]) -> list[FallbackParameterRule]:
        matched: list[FallbackParameterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_rules(
    store: FallbackParameterRuleStore,
    query: FallbackParameterRuleQuery,
) -> list[FallbackParameterRule]:
    return query.apply(store.list())


@dataclass
class FallbackParameterRuleReport:
    """Totals of fallback parameter rules by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_parameter_rule_report(
    title: str,
    items: list[FallbackParameterRule],
    clock: Clock,
) -> FallbackParameterRuleReport:
    groups: dict[str, list[FallbackParameterRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackParameterRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return FallbackParameterRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackParameterRuleService:
    """Moves fallback parameter rules through their life cycle and keeps a journal of what it did."""

    store: FallbackParameterRuleStore
    validator: FallbackParameterRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackParameterRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackParameterRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_fallback_parameter_rule_service(
    store: FallbackParameterRuleStore,
    clock: Clock,
) -> FallbackParameterRuleService:
    return FallbackParameterRuleService(
        store=store,
        validator=default_fallback_parameter_rule_validator(),
        clock=clock,
        journal=[],
    )


def fallback_parameter_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_fallback_parameter_rule_code(code: str) -> str:
    """Puts a fallback parameter rule code in its canonical FPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPR-"):
        return clean
    return f"FPR-{clean.replace(' ', '-')}"


def classify_fallback_parameter_rule(score: float) -> str:
    """Names the band a fallback parameter rule score falls in."""
    if score < 33.5:
        return "medium"
    if score < 38.1:
        return "low"
    if score < 98.9:
        return "critical"
    return "elevated"
