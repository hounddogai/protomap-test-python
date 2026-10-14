"""Tiered masking rule scores: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredMaskingRuleScoreStatus(StrEnum):
    """Where a tiered masking rule score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredMaskingRuleScore:
    """The record of a tiered masking rule score and its current status."""

    code: str
    label: str
    minimum: float
    owner_id: str
    margin: float
    freshness_hours: int
    duration_minutes: int
    bytes_scanned: int
    visible: bool
    status: TieredMaskingRuleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRuleScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRuleScoreStatus) -> bool:
        match self.status:
            case TieredMaskingRuleScoreStatus.IDLE:
                match next_:
                    case TieredMaskingRuleScoreStatus.DRAINING | TieredMaskingRuleScoreStatus.STOPPED:
                        return True
                return False
            case TieredMaskingRuleScoreStatus.WARMING:
                return next_ == TieredMaskingRuleScoreStatus.READY or next_ == TieredMaskingRuleScoreStatus.STOPPED
            case TieredMaskingRuleScoreStatus.READY:
                return next_ == TieredMaskingRuleScoreStatus.DRAINING
            case TieredMaskingRuleScoreStatus.DRAINING:
                match next_:
                    case TieredMaskingRuleScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredMaskingRuleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.minimum - float(self.freshness_hours), 2)

    def copy(self) -> TieredMaskingRuleScore:
        return TieredMaskingRuleScore(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            owner_id=self.owner_id,
            margin=self.margin,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            bytes_scanned=self.bytes_scanned,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_masking_rule_score(code: str, label: str) -> TieredMaskingRuleScore:
    """Starts a tiered masking rule score in status idle."""
    return TieredMaskingRuleScore(
        code=code,
        label=label,
        minimum=0.0,
        owner_id="",
        margin=0.0,
        freshness_hours=0,
        duration_minutes=0,
        bytes_scanned=0,
        visible=False,
        status=TieredMaskingRuleScoreStatus.IDLE,
    )


class TieredMaskingRuleScoreRule(Protocol):
    """A rule a tiered masking rule score must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRuleScore) -> list[str]: ...


@dataclass
class TieredMaskingRuleScoreLabelLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRuleScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRuleScoreRequiredLabelRule:
    message: str

    def check(self, item: TieredMaskingRuleScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMaskingRuleScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TieredMaskingRuleScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class TieredMaskingRuleScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredMaskingRuleScore) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class TieredMaskingRuleScoreValidator:
    """Runs every rule of a tiered masking rule score."""

    rules: list[TieredMaskingRuleScoreRule]

    def validate(self, item: TieredMaskingRuleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMaskingRuleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRuleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_score_validator() -> TieredMaskingRuleScoreValidator:
    return TieredMaskingRuleScoreValidator(
        rules=[TieredMaskingRuleScoreLabelLengthRule(max_length=255), TieredMaskingRuleScoreRequiredLabelRule(message="tiered masking rule score needs an entry"), TieredMaskingRuleScoreAllowedLabelRule(allowed=[]), TieredMaskingRuleScoreMarginRangeRule(min=4.2, max=182.5)],
    )


class TieredMaskingRuleScoreStore(Protocol):
    """Keeps tiered masking rule scores by code."""

    def find(self, code: str) -> TieredMaskingRuleScore | None: ...

    def save(self, item: TieredMaskingRuleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMaskingRuleScore]: ...


@dataclass
class MemoryTieredMaskingRuleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMaskingRuleScore]
    order: list[str]

    def find(self, code: str) -> TieredMaskingRuleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMaskingRuleScore) -> None:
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

    def list(self) -> list[TieredMaskingRuleScore]:
        out: list[TieredMaskingRuleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_masking_rule_score_store() -> TieredMaskingRuleScoreStore:
    return MemoryTieredMaskingRuleScoreStore(items={}, order=[])


@dataclass
class CachedTieredMaskingRuleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMaskingRuleScoreStore
    entries: dict[str, TieredMaskingRuleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMaskingRuleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMaskingRuleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMaskingRuleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMaskingRuleScore]:
        return self.inner.list()


def new_cached_tiered_masking_rule_score_store(
    inner: MemoryTieredMaskingRuleScoreStore,
    ttl: int,
    clock: Clock,
) -> TieredMaskingRuleScoreStore:
    return CachedTieredMaskingRuleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMaskingRuleScoreQuery:
    """Selects tiered masking rule scores. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMaskingRuleScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMaskingRuleScore]) -> list[TieredMaskingRuleScore]:
        matched: list[TieredMaskingRuleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_masking_rule_scores(
    store: TieredMaskingRuleScoreStore,
    query: TieredMaskingRuleScoreQuery,
) -> list[TieredMaskingRuleScore]:
    return query.apply(store.list())


@dataclass
class TieredMaskingRuleScoreReport:
    """Totals of tiered masking rule scores by label."""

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


def build_tiered_masking_rule_score_report(
    title: str,
    items: list[TieredMaskingRuleScore],
    clock: Clock,
) -> TieredMaskingRuleScoreReport:
    groups: dict[str, list[TieredMaskingRuleScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredMaskingRuleScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return TieredMaskingRuleScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_masking_rule_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_masking_rule_score_code(code: str) -> str:
    """Puts a tiered masking rule score code in its canonical TMRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMRS-"):
        return clean
    return f"TMRS-{clean.replace(' ', '-')}"
