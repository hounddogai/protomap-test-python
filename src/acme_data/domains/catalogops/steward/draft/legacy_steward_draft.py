"""Legacy steward drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyStewardDraftStatus(StrEnum):
    """Where a legacy steward draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyStewardDraft:
    """One legacy steward draft, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    budget: float
    tags: list[str]
    retries: int
    summary: str
    schema_version: int
    status: LegacyStewardDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStewardDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyStewardDraftStatus) -> bool:
        match self.status:
            case LegacyStewardDraftStatus.CREATED:
                match next_:
                    case LegacyStewardDraftStatus.RETIRED:
                        return True
                return False
            case LegacyStewardDraftStatus.VALIDATED:
                return next_ == LegacyStewardDraftStatus.PUBLISHED
            case LegacyStewardDraftStatus.PUBLISHED:
                match next_:
                    case LegacyStewardDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyStewardDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy steward draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.budget - float(self.retries), 2)

    def copy(self) -> LegacyStewardDraft:
        return LegacyStewardDraft(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            budget=self.budget,
            tags=self.tags,
            retries=self.retries,
            summary=self.summary,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_steward_draft(code: str, label: str) -> LegacyStewardDraft:
    """Starts a legacy steward draft in status created."""
    return LegacyStewardDraft(
        code=code,
        label=label,
        window_days=0,
        budget=0.0,
        tags=[],
        retries=0,
        summary="",
        schema_version=0,
        status=LegacyStewardDraftStatus.CREATED,
    )


class LegacyStewardDraftRule(Protocol):
    """A rule a legacy steward draft must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStewardDraft) -> list[str]: ...


@dataclass
class LegacyStewardDraftRequiredLabelRule:
    message: str

    def check(self, item: LegacyStewardDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStewardDraftAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: LegacyStewardDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is unknown"]
        return []


@dataclass
class LegacyStewardDraftCodeLengthRule:
    max_length: int

    def check(self, item: LegacyStewardDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStewardDraftCodePrefixRule:
    prefix: str

    def check(self, item: LegacyStewardDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyStewardDraftRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyStewardDraft) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyStewardDraftValidator:
    """Runs every rule of a legacy steward draft."""

    rules: list[LegacyStewardDraftRule]

    def validate(self, item: LegacyStewardDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyStewardDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStewardDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_steward_draft_validator() -> LegacyStewardDraftValidator:
    return LegacyStewardDraftValidator(
        rules=[LegacyStewardDraftRequiredLabelRule(message="legacy steward draft needs a value"), LegacyStewardDraftAllowedSummaryRule(allowed=["default"]), LegacyStewardDraftCodeLengthRule(max_length=64), LegacyStewardDraftCodePrefixRule(prefix="OPS"), LegacyStewardDraftRetriesRangeRule(min=255, max=1000)],
    )


class LegacyStewardDraftStore(Protocol):
    """Keeps legacy steward drafts by code."""

    def find(self, code: str) -> LegacyStewardDraft | None: ...

    def save(self, item: LegacyStewardDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStewardDraft]: ...


@dataclass
class MemoryLegacyStewardDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStewardDraft]
    order: list[str]

    def find(self, code: str) -> LegacyStewardDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStewardDraft) -> None:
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

    def list(self) -> list[LegacyStewardDraft]:
        out: list[LegacyStewardDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_steward_draft_store() -> LegacyStewardDraftStore:
    return MemoryLegacyStewardDraftStore(items={}, order=[])


@dataclass
class CachedLegacyStewardDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStewardDraftStore
    entries: dict[str, LegacyStewardDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStewardDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStewardDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStewardDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStewardDraft]:
        return self.inner.list()


def new_cached_legacy_steward_draft_store(
    inner: MemoryLegacyStewardDraftStore,
    ttl: int,
    clock: Clock,
) -> LegacyStewardDraftStore:
    return CachedLegacyStewardDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStewardDraftQuery:
    """Selects legacy steward drafts. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStewardDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStewardDraft]) -> list[LegacyStewardDraft]:
        matched: list[LegacyStewardDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_steward_drafts(
    store: LegacyStewardDraftStore,
    query: LegacyStewardDraftQuery,
) -> list[LegacyStewardDraft]:
    return query.apply(store.list())


class LegacyStewardDraftModifier(Protocol):
    """One step of the legacy steward draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyStewardDraft, value: float) -> float: ...


@dataclass
class TieredLegacyStewardDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyStewardDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyStewardDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyStewardDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelLegacyStewardDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyStewardDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyStewardDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyStewardDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyStewardDraftEngine:
    """Runs the legacy steward draft steps in order and keeps a trace of each."""

    steps: list[LegacyStewardDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyStewardDraft) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyStewardDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_steward_draft_engine() -> LegacyStewardDraftEngine:
    return LegacyStewardDraftEngine(
        steps=[TieredLegacyStewardDraftAdjuster(bounds=[1096.0, 5797.0, 9353.0], rates=[0.95, 1.07, 1.02]), CapLegacyStewardDraftAdjuster(cap=10664.0), LabelLegacyStewardDraftAdjuster(factors={"east": 0.83, "central": 1.1, "west": 1.11}), RoundingLegacyStewardDraftAdjuster(step=1.0)],
        trace=[],
        floor=4.3,
        ceiling=63541.5,
    )


@dataclass
class LegacyStewardDraftView:
    """How screens and exports show a legacy steward draft."""

    code_text: str
    label: str
    window_days: str
    budget: str
    retries_text: str
    summary_text: str
    schema_version: str
    status_label: str


def to_legacy_steward_draft_view(item: LegacyStewardDraft) -> LegacyStewardDraftView:
    return LegacyStewardDraftView(
        code_text=item.code,
        label=item.label,
        window_days=str(item.window_days),
        budget=format(item.budget, ".2f"),
        retries_text=str(item.retries),
        summary_text=item.summary,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_steward_draft_views(items: list[LegacyStewardDraft]) -> list[LegacyStewardDraftView]:
    views: list[LegacyStewardDraftView] = []
    for item in items:
        views.append(to_legacy_steward_draft_view(item))
    return views


def sum_legacy_steward_draft_view(view: LegacyStewardDraftView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget)
    parsed_retries = int(view.retries_text)
    return float(parsed_window_days) + parsed_budget + float(parsed_retries)


def legacy_steward_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_legacy_steward_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-steward-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_steward_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69413.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69413.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_steward_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
