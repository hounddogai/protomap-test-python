"""Regional experiment drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalExperimentDraftStatus(StrEnum):
    """Where a regional experiment draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalExperimentDraft:
    """One regional experiment draft, with what the planners need to act on it."""

    code: str
    label: str
    notes: str
    archived: bool
    timezone: str
    currency: str
    locale: str
    priority: int
    attempts: int
    region: str
    model_id: str
    status: RegionalExperimentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExperimentDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalExperimentDraftStatus) -> bool:
        match self.status:
            case RegionalExperimentDraftStatus.PROPOSED:
                return next_ == RegionalExperimentDraftStatus.REJECTED or next_ == RegionalExperimentDraftStatus.WITHDRAWN
            case RegionalExperimentDraftStatus.APPROVED:
                match next_:
                    case RegionalExperimentDraftStatus.REJECTED | RegionalExperimentDraftStatus.WITHDRAWN:
                        return True
                return False
            case RegionalExperimentDraftStatus.REJECTED:
                return next_ == RegionalExperimentDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalExperimentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional experiment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) + float(self.priority), 2)

    def copy(self) -> RegionalExperimentDraft:
        return RegionalExperimentDraft(
            code=self.code,
            label=self.label,
            notes=self.notes,
            archived=self.archived,
            timezone=self.timezone,
            currency=self.currency,
            locale=self.locale,
            priority=self.priority,
            attempts=self.attempts,
            region=self.region,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_experiment_draft(code: str, label: str) -> RegionalExperimentDraft:
    """Starts a regional experiment draft in status proposed."""
    return RegionalExperimentDraft(
        code=code,
        label=label,
        notes="",
        archived=False,
        timezone="",
        currency="",
        locale="",
        priority=0,
        attempts=0,
        region="",
        model_id="",
        status=RegionalExperimentDraftStatus.PROPOSED,
    )


class RegionalExperimentDraftRule(Protocol):
    """A rule a regional experiment draft must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExperimentDraft) -> list[str]: ...


@dataclass
class RegionalExperimentDraftRequiredNotesRule:
    message: str

    def check(self, item: RegionalExperimentDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentDraftPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExperimentDraft) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExperimentDraftCodeLengthRule:
    max_length: int

    def check(self, item: RegionalExperimentDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExperimentDraftRequiredLabelRule:
    message: str

    def check(self, item: RegionalExperimentDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentDraftRequiredTimezoneRule:
    message: str

    def check(self, item: RegionalExperimentDraft) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentDraftValidator:
    """Runs every rule of a regional experiment draft."""

    rules: list[RegionalExperimentDraftRule]

    def validate(self, item: RegionalExperimentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExperimentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExperimentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_experiment_draft_validator() -> RegionalExperimentDraftValidator:
    return RegionalExperimentDraftValidator(
        rules=[RegionalExperimentDraftRequiredNotesRule(message="regional experiment draft needs this field"), RegionalExperimentDraftPriorityRangeRule(min=16, max=3600), RegionalExperimentDraftCodeLengthRule(max_length=80), RegionalExperimentDraftRequiredLabelRule(message="regional experiment draft needs an entry"), RegionalExperimentDraftRequiredTimezoneRule(message="regional experiment draft needs this field")],
    )


class RegionalExperimentDraftStore(Protocol):
    """Keeps regional experiment drafts by code."""

    def find(self, code: str) -> RegionalExperimentDraft | None: ...

    def save(self, item: RegionalExperimentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExperimentDraft]: ...


@dataclass
class MemoryRegionalExperimentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExperimentDraft]
    order: list[str]

    def find(self, code: str) -> RegionalExperimentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExperimentDraft) -> None:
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

    def list(self) -> list[RegionalExperimentDraft]:
        out: list[RegionalExperimentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_experiment_draft_store() -> RegionalExperimentDraftStore:
    return MemoryRegionalExperimentDraftStore(items={}, order=[])


@dataclass
class CachedRegionalExperimentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExperimentDraftStore
    entries: dict[str, RegionalExperimentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExperimentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExperimentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExperimentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExperimentDraft]:
        return self.inner.list()


def new_cached_regional_experiment_draft_store(
    inner: MemoryRegionalExperimentDraftStore,
    ttl: int,
    clock: Clock,
) -> RegionalExperimentDraftStore:
    return CachedRegionalExperimentDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExperimentDraftQuery:
    """Selects regional experiment drafts. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExperimentDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExperimentDraft]) -> list[RegionalExperimentDraft]:
        matched: list[RegionalExperimentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_experiment_drafts(
    store: RegionalExperimentDraftStore,
    query: RegionalExperimentDraftQuery,
) -> list[RegionalExperimentDraft]:
    return query.apply(store.list())


class RegionalExperimentDraftAdjuster(Protocol):
    """One step of the regional experiment draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float: ...


@dataclass
class RoundingRegionalExperimentDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalExperimentDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalExperimentDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalExperimentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalExperimentDraftAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalExperimentDraft, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RegionalExperimentDraftEngine:
    """Runs the regional experiment draft steps in order and keeps a trace of each."""

    steps: list[RegionalExperimentDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalExperimentDraft) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalExperimentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_experiment_draft_engine(flags: Registry) -> RegionalExperimentDraftEngine:
    return RegionalExperimentDraftEngine(
        steps=[RoundingRegionalExperimentDraftAdjuster(step=0.5), TieredRegionalExperimentDraftAdjuster(bounds=[4178.0, 6471.0, 8001.0, 8225.0], rates=[1.17, 0.8, 1.01, 0.83]), FlaggedRegionalExperimentDraftAdjuster(flags=flags, flag="regional-experiment-draft-pending", percent=-1.0), LocaleRegionalExperimentDraftAdjuster(factors={"retail": 0.7, "south": 0.96}), RegionalExperimentDraftAttemptsOffsetAdjuster(weight=1.6)],
        trace=[],
        floor=3.7,
        ceiling=50221.7,
    )


@dataclass
class RegionalExperimentDraftView:
    """How screens and exports show a regional experiment draft."""

    code: str
    label: str
    notes: str
    archived: str
    timezone: str
    currency: str
    locale: str
    priority: str
    attempts: str
    region: str
    model_id: str
    status_label: str


def to_regional_experiment_draft_view(item: RegionalExperimentDraft) -> RegionalExperimentDraftView:
    return RegionalExperimentDraftView(
        code=item.code,
        label=item.label,
        notes=item.notes,
        archived=f"{item.archived}",
        timezone=truncate(item.timezone, 80),
        currency=item.currency,
        locale=item.locale,
        priority=str(item.priority),
        attempts=str(item.attempts),
        region=item.region,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_experiment_draft_views(items: list[RegionalExperimentDraft]) -> list[RegionalExperimentDraftView]:
    views: list[RegionalExperimentDraftView] = []
    for item in items:
        views.append(to_regional_experiment_draft_view(item))
    return views


def sum_regional_experiment_draft_view(view: RegionalExperimentDraftView) -> float:
    parsed_priority = int(view.priority)
    parsed_attempts = int(view.attempts)
    return float(parsed_priority) + float(parsed_attempts)


def probe_regional_experiment_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-experiment-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_experiment_draft_code(code: str) -> str:
    """Puts a regional experiment draft code in its canonical RED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RED-"):
        return clean
    return f"RED-{clean.replace(' ', '-')}"
