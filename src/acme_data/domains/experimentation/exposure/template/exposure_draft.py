"""Exposure drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureDraftStatus(StrEnum):
    """Where a exposure draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExposureDraft:
    """The record of a exposure draft and its current status."""

    code: str
    title: str
    summary: str
    grace_days: int
    segment: str
    tags: list[str]
    weight: float
    attempts: int
    status: ExposureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureDraftStatus) -> bool:
        match self.status:
            case ExposureDraftStatus.REQUESTED:
                return next_ == ExposureDraftStatus.GRANTED or next_ == ExposureDraftStatus.EXPIRED
            case ExposureDraftStatus.GRANTED:
                match next_:
                    case ExposureDraftStatus.REVOKED:
                        return True
                return False
            case ExposureDraftStatus.REVOKED:
                return next_ == ExposureDraftStatus.EXPIRED
        return False

    def move_to(self, next_: ExposureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'exposure draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.grace_days) + float(self.attempts), 2)

    def copy(self) -> ExposureDraft:
        return ExposureDraft(
            code=self.code,
            title=self.title,
            summary=self.summary,
            grace_days=self.grace_days,
            segment=self.segment,
            tags=self.tags,
            weight=self.weight,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_draft(code: str, title: str) -> ExposureDraft:
    """Starts a exposure draft in status requested."""
    return ExposureDraft(
        code=code,
        title=title,
        summary="",
        grace_days=0,
        segment="",
        tags=[],
        weight=0.0,
        attempts=0,
        status=ExposureDraftStatus.REQUESTED,
    )


class ExposureDraftRule(Protocol):
    """A rule a exposure draft must pass. Check returns its problems, or none."""

    def check(self, item: ExposureDraft) -> list[str]: ...


@dataclass
class ExposureDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: ExposureDraft) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ExposureDraftTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ExposureDraft) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ExposureDraftAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExposureDraft) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ExposureDraftCodePrefixRule:
    prefix: str

    def check(self, item: ExposureDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureDraftValidator:
    """Runs every rule of a exposure draft."""

    rules: list[ExposureDraftRule]

    def validate(self, item: ExposureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_draft_validator() -> ExposureDraftValidator:
    return ExposureDraftValidator(
        rules=[ExposureDraftWeightRangeRule(min=9.8, max=247.7), ExposureDraftTagsLimitRule(max_count=86400, banned=["fallback", "default"]), ExposureDraftAttemptsRangeRule(min=3600, max=86400), ExposureDraftCodePrefixRule(prefix="OPS")],
    )


class ExposureDraftStore(Protocol):
    """Keeps exposure drafts by code."""

    def find(self, code: str) -> ExposureDraft | None: ...

    def save(self, item: ExposureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureDraft]: ...


@dataclass
class MemoryExposureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureDraft]
    order: list[str]

    def find(self, code: str) -> ExposureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureDraft) -> None:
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

    def list(self) -> list[ExposureDraft]:
        out: list[ExposureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_draft_store() -> ExposureDraftStore:
    return MemoryExposureDraftStore(items={}, order=[])


@dataclass
class CachedExposureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureDraftStore
    entries: dict[str, ExposureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureDraft]:
        return self.inner.list()


def new_cached_exposure_draft_store(inner: MemoryExposureDraftStore, ttl: int, clock: Clock) -> ExposureDraftStore:
    return CachedExposureDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureDraftQuery:
    """Selects exposure drafts. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureDraft]) -> list[ExposureDraft]:
        matched: list[ExposureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_drafts(store: ExposureDraftStore, query: ExposureDraftQuery) -> list[ExposureDraft]:
    return query.apply(store.list())


class ExposureDraftFactor(Protocol):
    """One step of the exposure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureDraft, value: float) -> float: ...


@dataclass
class RoundingExposureDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExposureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExposureDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExposureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureDraftEngine:
    """Runs the exposure draft steps in order and keeps a trace of each."""

    steps: list[ExposureDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureDraft) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_draft_engine() -> ExposureDraftEngine:
    return ExposureDraftEngine(
        steps=[RoundingExposureDraftAdjuster(step=0.05), PercentExposureDraftAdjuster(percent=-23.8), TieredExposureDraftAdjuster(bounds=[2469.0, 3609.0, 8037.0], rates=[0.87, 1.13, 1.18]), MinimumExposureDraftAdjuster(minimum=27.8), CapExposureDraftAdjuster(cap=13449.0)],
        trace=[],
        floor=1.1,
        ceiling=49426.3,
    )


@dataclass
class ExposureDraftReport:
    """Totals of exposure drafts by segment."""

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


def build_exposure_draft_report(title: str, items: list[ExposureDraft], clock: Clock) -> ExposureDraftReport:
    groups: dict[str, list[ExposureDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExposureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureDraftCoordinator:
    """Moves exposure drafts through their life cycle and keeps a journal of what it did."""

    store: ExposureDraftStore
    validator: ExposureDraftValidator
    clock: Clock
    journal: list[str]
    engine: ExposureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureDraftStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_exposure_draft_coordinator(store: ExposureDraftStore, clock: Clock) -> ExposureDraftCoordinator:
    return ExposureDraftCoordinator(
        store=store,
        validator=default_exposure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_draft_engine(),
    )


def probe_exposure_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_exposure_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_exposure_draft(score: float) -> str:
    """Names the band a exposure draft score falls in."""
    if score < 10.6:
        return "elevated"
    if score < 46.2:
        return "minimal"
    if score < 66.7:
        return "critical"
    return "high"
