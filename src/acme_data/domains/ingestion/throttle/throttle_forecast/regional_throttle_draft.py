"""Regional throttle drafts: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalThrottleDraftStatus(StrEnum):
    """Where a regional throttle draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalThrottleDraft:
    """The record of a regional throttle draft and its current status."""

    code: str
    label: str
    owner_team: str
    row_count: int
    phone: str
    segment: str
    country: str
    null_ratio: float
    timezone: str
    attributes: dict[str, str]
    status: RegionalThrottleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalThrottleDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalThrottleDraftStatus) -> bool:
        match self.status:
            case RegionalThrottleDraftStatus.REQUESTED:
                return next_ == RegionalThrottleDraftStatus.REVOKED or next_ == RegionalThrottleDraftStatus.EXPIRED
            case RegionalThrottleDraftStatus.GRANTED:
                return next_ == RegionalThrottleDraftStatus.REVOKED or next_ == RegionalThrottleDraftStatus.EXPIRED
            case RegionalThrottleDraftStatus.REVOKED:
                match next_:
                    case RegionalThrottleDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalThrottleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional throttle draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional throttle draft'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.null_ratio + float(self.row_count), 2)

    def copy(self) -> RegionalThrottleDraft:
        return RegionalThrottleDraft(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            row_count=self.row_count,
            phone=self.phone,
            segment=self.segment,
            country=self.country,
            null_ratio=self.null_ratio,
            timezone=self.timezone,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_throttle_draft(code: str, label: str) -> RegionalThrottleDraft:
    """Starts a regional throttle draft in status requested."""
    return RegionalThrottleDraft(
        code=code,
        label=label,
        owner_team="",
        row_count=0,
        phone="",
        segment="",
        country="",
        null_ratio=0.0,
        timezone="",
        attributes={},
        status=RegionalThrottleDraftStatus.REQUESTED,
    )


class RegionalThrottleDraftRule(Protocol):
    """A rule a regional throttle draft must pass. Check returns its problems, or none."""

    def check(self, item: RegionalThrottleDraft) -> list[str]: ...


@dataclass
class RegionalThrottleDraftRequiredLabelRule:
    message: str

    def check(self, item: RegionalThrottleDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleDraftCodePrefixRule:
    prefix: str

    def check(self, item: RegionalThrottleDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalThrottleDraftRequiredPhoneRule:
    message: str

    def check(self, item: RegionalThrottleDraft) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleDraftValidator:
    """Runs every rule of a regional throttle draft."""

    rules: list[RegionalThrottleDraftRule]

    def validate(self, item: RegionalThrottleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalThrottleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalThrottleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_throttle_draft_validator() -> RegionalThrottleDraftValidator:
    return RegionalThrottleDraftValidator(
        rules=[RegionalThrottleDraftRequiredLabelRule(message="regional throttle draft needs a value"), RegionalThrottleDraftCodePrefixRule(prefix="X"), RegionalThrottleDraftRequiredPhoneRule(message="regional throttle draft needs an entry")],
    )


class RegionalThrottleDraftStore(Protocol):
    """Keeps regional throttle drafts by code."""

    def find(self, code: str) -> RegionalThrottleDraft | None: ...

    def save(self, item: RegionalThrottleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalThrottleDraft]: ...


@dataclass
class MemoryRegionalThrottleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalThrottleDraft]
    order: list[str]

    def find(self, code: str) -> RegionalThrottleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalThrottleDraft) -> None:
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

    def list(self) -> list[RegionalThrottleDraft]:
        out: list[RegionalThrottleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_throttle_draft_store() -> RegionalThrottleDraftStore:
    return MemoryRegionalThrottleDraftStore(items={}, order=[])


@dataclass
class CachedRegionalThrottleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalThrottleDraftStore
    entries: dict[str, RegionalThrottleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalThrottleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalThrottleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalThrottleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalThrottleDraft]:
        return self.inner.list()


def new_cached_regional_throttle_draft_store(
    inner: MemoryRegionalThrottleDraftStore,
    ttl: int,
    clock: Clock,
) -> RegionalThrottleDraftStore:
    return CachedRegionalThrottleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalThrottleDraftQuery:
    """Selects regional throttle drafts. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalThrottleDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalThrottleDraft]) -> list[RegionalThrottleDraft]:
        matched: list[RegionalThrottleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_throttle_drafts(
    store: RegionalThrottleDraftStore,
    query: RegionalThrottleDraftQuery,
) -> list[RegionalThrottleDraft]:
    return query.apply(store.list())


class RegionalThrottleDraftAdjuster(Protocol):
    """One step of the regional throttle draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalThrottleDraft, value: float) -> float: ...


@dataclass
class MinimumRegionalThrottleDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalThrottleDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamRegionalThrottleDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RegionalThrottleDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalThrottleDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalThrottleDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalThrottleDraftEngine:
    """Runs the regional throttle draft steps in order and keeps a trace of each."""

    steps: list[RegionalThrottleDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalThrottleDraft) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RegionalThrottleDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_throttle_draft_engine(flags: Registry) -> RegionalThrottleDraftEngine:
    return RegionalThrottleDraftEngine(
        steps=[MinimumRegionalThrottleDraftAdjuster(minimum=18.2), OwnerTeamRegionalThrottleDraftAdjuster(factors={"south": 1.19, "retail": 1.4}), FlaggedRegionalThrottleDraftAdjuster(flags=flags, flag="regional-throttle-draft-rolling", percent=-4.5)],
        trace=[],
        floor=1.1,
        ceiling=74087.3,
    )


@dataclass
class RegionalThrottleDraftReport:
    """Totals of regional throttle drafts by owner team."""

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


def build_regional_throttle_draft_report(
    title: str,
    items: list[RegionalThrottleDraft],
    clock: Clock,
) -> RegionalThrottleDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalThrottleDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_throttle_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-throttle-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_throttle_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_throttle_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76037.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76037.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_throttle_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
