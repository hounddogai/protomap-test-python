"""Fallback budget drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackBudgetDraftStatus(StrEnum):
    """Where a fallback budget draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackBudgetDraft:
    """A fallback budget draft. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    limit: int
    job_id: str
    description: str
    score: float
    segment: str
    status: FallbackBudgetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBudgetDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackBudgetDraftStatus) -> bool:
        match self.status:
            case FallbackBudgetDraftStatus.CREATED:
                return next_ == FallbackBudgetDraftStatus.PUBLISHED or next_ == FallbackBudgetDraftStatus.RETIRED
            case FallbackBudgetDraftStatus.VALIDATED:
                return next_ == FallbackBudgetDraftStatus.PUBLISHED or next_ == FallbackBudgetDraftStatus.RETIRED
            case FallbackBudgetDraftStatus.PUBLISHED:
                match next_:
                    case FallbackBudgetDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBudgetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback budget draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.limit) + self.score, 2)

    def copy(self) -> FallbackBudgetDraft:
        return FallbackBudgetDraft(
            code=self.code,
            title=self.title,
            drift=self.drift,
            limit=self.limit,
            job_id=self.job_id,
            description=self.description,
            score=self.score,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_budget_draft(code: str, title: str) -> FallbackBudgetDraft:
    """Starts a fallback budget draft in status created."""
    return FallbackBudgetDraft(
        code=code,
        title=title,
        drift=0.0,
        limit=0,
        job_id="",
        description="",
        score=0.0,
        segment="",
        status=FallbackBudgetDraftStatus.CREATED,
    )


class FallbackBudgetDraftRule(Protocol):
    """A rule a fallback budget draft must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBudgetDraft) -> list[str]: ...


@dataclass
class FallbackBudgetDraftScoreRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBudgetDraft) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBudgetDraftDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBudgetDraft) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBudgetDraftCodePrefixRule:
    prefix: str

    def check(self, item: FallbackBudgetDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackBudgetDraftValidator:
    """Runs every rule of a fallback budget draft."""

    rules: list[FallbackBudgetDraftRule]

    def validate(self, item: FallbackBudgetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackBudgetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBudgetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_budget_draft_validator() -> FallbackBudgetDraftValidator:
    return FallbackBudgetDraftValidator(
        rules=[FallbackBudgetDraftScoreRangeRule(min=1.7, max=1322.2), FallbackBudgetDraftDriftRangeRule(min=8.9, max=3193.0), FallbackBudgetDraftCodePrefixRule(prefix="X")],
    )


class FallbackBudgetDraftStore(Protocol):
    """Keeps fallback budget drafts by code."""

    def find(self, code: str) -> FallbackBudgetDraft | None: ...

    def save(self, item: FallbackBudgetDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackBudgetDraft]: ...


@dataclass
class MemoryFallbackBudgetDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackBudgetDraft]
    order: list[str]

    def find(self, code: str) -> FallbackBudgetDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackBudgetDraft) -> None:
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

    def list(self) -> list[FallbackBudgetDraft]:
        out: list[FallbackBudgetDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_budget_draft_store() -> FallbackBudgetDraftStore:
    return MemoryFallbackBudgetDraftStore(items={}, order=[])


@dataclass
class CachedFallbackBudgetDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackBudgetDraftStore
    entries: dict[str, FallbackBudgetDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackBudgetDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackBudgetDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackBudgetDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackBudgetDraft]:
        return self.inner.list()


def new_cached_fallback_budget_draft_store(
    inner: MemoryFallbackBudgetDraftStore,
    ttl: int,
    clock: Clock,
) -> FallbackBudgetDraftStore:
    return CachedFallbackBudgetDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackBudgetDraftQuery:
    """Selects fallback budget drafts. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackBudgetDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackBudgetDraft]) -> list[FallbackBudgetDraft]:
        matched: list[FallbackBudgetDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_budget_drafts(
    store: FallbackBudgetDraftStore,
    query: FallbackBudgetDraftQuery,
) -> list[FallbackBudgetDraft]:
    return query.apply(store.list())


class FallbackBudgetDraftModifier(Protocol):
    """One step of the fallback budget draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float: ...


@dataclass
class RoundingFallbackBudgetDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackBudgetDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackBudgetDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackBudgetDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentFallbackBudgetDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackBudgetDraftDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: FallbackBudgetDraft, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FallbackBudgetDraftEngine:
    """Runs the fallback budget draft steps in order and keeps a trace of each."""

    steps: list[FallbackBudgetDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackBudgetDraft) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackBudgetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_budget_draft_engine() -> FallbackBudgetDraftEngine:
    return FallbackBudgetDraftEngine(
        steps=[RoundingFallbackBudgetDraftAdjuster(step=0.25), MinimumFallbackBudgetDraftAdjuster(minimum=5.8), TieredFallbackBudgetDraftAdjuster(bounds=[647.0, 4214.0], rates=[1.05, 0.93]), CapFallbackBudgetDraftAdjuster(cap=8593.0), SegmentFallbackBudgetDraftAdjuster(factors={"north": 1.17, "online": 0.97, "west": 1.35}), FallbackBudgetDraftDriftOffsetAdjuster(weight=0.9)],
        trace=[],
        floor=0.7,
        ceiling=27032.4,
    )


@dataclass
class FallbackBudgetDraftView:
    """How screens and exports show a fallback budget draft."""

    code: str
    title: str
    drift_text: str
    limit_text: str
    job_id_text: str
    description_text: str
    score: str
    segment: str
    status_label: str


def to_fallback_budget_draft_view(item: FallbackBudgetDraft) -> FallbackBudgetDraftView:
    return FallbackBudgetDraftView(
        code=item.code,
        title=truncate(item.title, 80),
        drift_text=format(item.drift, ".2f"),
        limit_text=str(item.limit),
        job_id_text=truncate(item.job_id, 64),
        description_text=item.description,
        score=format(item.score, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_budget_draft_views(items: list[FallbackBudgetDraft]) -> list[FallbackBudgetDraftView]:
    views: list[FallbackBudgetDraftView] = []
    for item in items:
        views.append(to_fallback_budget_draft_view(item))
    return views


def sum_fallback_budget_draft_view(view: FallbackBudgetDraftView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_limit = int(view.limit_text)
    parsed_score = float(view.score)
    return parsed_drift + float(parsed_limit) + parsed_score


def fallback_budget_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def fallback_budget_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_budget_draft_code(code: str) -> str:
    """Puts a fallback budget draft code in its canonical FBD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FBD-"):
        return clean
    return f"FBD-{clean.replace(' ', '-')}"


def probe_fallback_budget_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-budget-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
