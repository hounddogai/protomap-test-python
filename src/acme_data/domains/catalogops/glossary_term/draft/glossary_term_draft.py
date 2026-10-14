"""Glossary term drafts: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlossaryTermDraftStatus(StrEnum):
    """Where a glossary term draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermDraft:
    """One glossary term draft, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    channel: str
    maximum: float
    row_count: int
    feature_name: str
    approved: bool
    status: GlossaryTermDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermDraftStatus) -> bool:
        match self.status:
            case GlossaryTermDraftStatus.CREATED:
                return next_ == GlossaryTermDraftStatus.VALIDATED or next_ == GlossaryTermDraftStatus.PUBLISHED
            case GlossaryTermDraftStatus.VALIDATED:
                match next_:
                    case GlossaryTermDraftStatus.PUBLISHED:
                        return True
                return False
            case GlossaryTermDraftStatus.PUBLISHED:
                return next_ == GlossaryTermDraftStatus.RETIRED
        return False

    def move_to(self, next_: GlossaryTermDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.maximum + float(self.version), 2)

    def copy(self) -> GlossaryTermDraft:
        return GlossaryTermDraft(
            code=self.code,
            label=self.label,
            version=self.version,
            channel=self.channel,
            maximum=self.maximum,
            row_count=self.row_count,
            feature_name=self.feature_name,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_glossary_term_draft(code: str, label: str) -> GlossaryTermDraft:
    """Starts a glossary term draft in status created."""
    return GlossaryTermDraft(
        code=code,
        label=label,
        version=0,
        channel="",
        maximum=0.0,
        row_count=0,
        feature_name="",
        approved=False,
        status=GlossaryTermDraftStatus.CREATED,
    )


class GlossaryTermDraftRule(Protocol):
    """A rule a glossary term draft must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermDraft) -> list[str]: ...


@dataclass
class GlossaryTermDraftAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: GlossaryTermDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is expired"]
        return []


@dataclass
class GlossaryTermDraftCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermDraftRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermDraft) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermDraftCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermDraftVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermDraft) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermDraftValidator:
    """Runs every rule of a glossary term draft."""

    rules: list[GlossaryTermDraftRule]

    def validate(self, item: GlossaryTermDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_draft_validator() -> GlossaryTermDraftValidator:
    return GlossaryTermDraftValidator(
        rules=[GlossaryTermDraftAllowedFeatureNameRule(allowed=["weighted"]), GlossaryTermDraftCodeLengthRule(max_length=3600), GlossaryTermDraftRowCountRangeRule(min=120, max=86400), GlossaryTermDraftCodePrefixRule(prefix="ACM"), GlossaryTermDraftVersionRangeRule(min=16, max=80)],
    )


class GlossaryTermDraftStore(Protocol):
    """Keeps glossary term drafts by code."""

    def find(self, code: str) -> GlossaryTermDraft | None: ...

    def save(self, item: GlossaryTermDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermDraft]: ...


@dataclass
class MemoryGlossaryTermDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermDraft]
    order: list[str]

    def find(self, code: str) -> GlossaryTermDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermDraft) -> None:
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

    def list(self) -> list[GlossaryTermDraft]:
        out: list[GlossaryTermDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_draft_store() -> GlossaryTermDraftStore:
    return MemoryGlossaryTermDraftStore(items={}, order=[])


@dataclass
class CachedGlossaryTermDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermDraftStore
    entries: dict[str, GlossaryTermDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermDraft]:
        return self.inner.list()


def new_cached_glossary_term_draft_store(
    inner: MemoryGlossaryTermDraftStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermDraftStore:
    return CachedGlossaryTermDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermDraftQuery:
    """Selects glossary term drafts. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermDraft]) -> list[GlossaryTermDraft]:
        matched: list[GlossaryTermDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_drafts(
    store: GlossaryTermDraftStore,
    query: GlossaryTermDraftQuery,
) -> list[GlossaryTermDraft]:
    return query.apply(store.list())


class GlossaryTermDraftStep(Protocol):
    """One step of the glossary term draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermDraft, value: float) -> float: ...


@dataclass
class CapGlossaryTermDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlossaryTermDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGlossaryTermDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermDraftMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: GlossaryTermDraft, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class GlossaryTermDraftEngine:
    """Runs the glossary term draft steps in order and keeps a trace of each."""

    steps: list[GlossaryTermDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermDraft) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_draft_engine(flags: Registry) -> GlossaryTermDraftEngine:
    return GlossaryTermDraftEngine(
        steps=[CapGlossaryTermDraftAdjuster(cap=16829.0), FlaggedGlossaryTermDraftAdjuster(flags=flags, flag="glossary-term-draft-tiered", percent=-7.7), MinimumGlossaryTermDraftAdjuster(minimum=10.0), PercentGlossaryTermDraftAdjuster(percent=22.3), ChannelGlossaryTermDraftAdjuster(factors={"retail": 1.15, "west": 1.24}), GlossaryTermDraftMaximumOffsetAdjuster(weight=0.65)],
        trace=[],
        floor=1.5,
        ceiling=4745.8,
    )


def glossary_term_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_glossary_term_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def glossary_term_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16578.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_glossary_term_draft(score: float) -> str:
    """Names the band a glossary term draft score falls in."""
    if score < 2.4:
        return "minimal"
    if score < 95.6:
        return "ok"
    return "medium"
