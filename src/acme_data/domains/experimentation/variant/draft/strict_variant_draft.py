"""Strict variant drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictVariantDraftStatus(StrEnum):
    """Where a strict variant draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictVariantDraft:
    """One strict variant draft, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    timezone: str
    external_ref: str
    description: str
    summary: str
    status: StrictVariantDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantDraftStatus) -> bool:
        match self.status:
            case StrictVariantDraftStatus.DRAFT:
                return next_ == StrictVariantDraftStatus.SUSPENDED
            case StrictVariantDraftStatus.PENDING:
                match next_:
                    case StrictVariantDraftStatus.CLOSED:
                        return True
                return False
            case StrictVariantDraftStatus.ACTIVE:
                match next_:
                    case StrictVariantDraftStatus.SUSPENDED | StrictVariantDraftStatus.CLOSED:
                        return True
                return False
            case StrictVariantDraftStatus.SUSPENDED:
                match next_:
                    case StrictVariantDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictVariantDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> StrictVariantDraft:
        return StrictVariantDraft(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            external_ref=self.external_ref,
            description=self.description,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_variant_draft(code: str, name: str) -> StrictVariantDraft:
    """Starts a strict variant draft in status draft."""
    return StrictVariantDraft(
        code=code,
        name=name,
        sample_rate=0.0,
        timezone="",
        external_ref="",
        description="",
        summary="",
        status=StrictVariantDraftStatus.DRAFT,
    )


class StrictVariantDraftRule(Protocol):
    """A rule a strict variant draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantDraft) -> list[str]: ...


@dataclass
class StrictVariantDraftRequiredCodeRule:
    message: str

    def check(self, item: StrictVariantDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantDraftSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictVariantDraft) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictVariantDraftCodePrefixRule:
    prefix: str

    def check(self, item: StrictVariantDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictVariantDraftNameLengthRule:
    max_length: int

    def check(self, item: StrictVariantDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantDraftRequiredTimezoneRule:
    message: str

    def check(self, item: StrictVariantDraft) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantDraftValidator:
    """Runs every rule of a strict variant draft."""

    rules: list[StrictVariantDraftRule]

    def validate(self, item: StrictVariantDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictVariantDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_draft_validator() -> StrictVariantDraftValidator:
    return StrictVariantDraftValidator(
        rules=[StrictVariantDraftRequiredCodeRule(message="strict variant draft needs a value"), StrictVariantDraftSampleRateRangeRule(min=2.9, max=1727.3), StrictVariantDraftCodePrefixRule(prefix="Q"), StrictVariantDraftNameLengthRule(max_length=80), StrictVariantDraftRequiredTimezoneRule(message="strict variant draft needs this field")],
    )


class StrictVariantDraftStore(Protocol):
    """Keeps strict variant drafts by code."""

    def find(self, code: str) -> StrictVariantDraft | None: ...

    def save(self, item: StrictVariantDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictVariantDraft]: ...


@dataclass
class MemoryStrictVariantDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictVariantDraft]
    order: list[str]

    def find(self, code: str) -> StrictVariantDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictVariantDraft) -> None:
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

    def list(self) -> list[StrictVariantDraft]:
        out: list[StrictVariantDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_variant_draft_store() -> StrictVariantDraftStore:
    return MemoryStrictVariantDraftStore(items={}, order=[])


@dataclass
class CachedStrictVariantDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictVariantDraftStore
    entries: dict[str, StrictVariantDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictVariantDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictVariantDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictVariantDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictVariantDraft]:
        return self.inner.list()


def new_cached_strict_variant_draft_store(
    inner: MemoryStrictVariantDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictVariantDraftStore:
    return CachedStrictVariantDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictVariantDraftQuery:
    """Selects strict variant drafts. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictVariantDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictVariantDraft]) -> list[StrictVariantDraft]:
        matched: list[StrictVariantDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_variant_drafts(
    store: StrictVariantDraftStore,
    query: StrictVariantDraftQuery,
) -> list[StrictVariantDraft]:
    return query.apply(store.list())


class StrictVariantDraftModifier(Protocol):
    """One step of the strict variant draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictVariantDraft, value: float) -> float: ...


@dataclass
class NameStrictVariantDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictVariantDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictVariantDraftSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: StrictVariantDraft, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumStrictVariantDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictVariantDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictVariantDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictVariantDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictVariantDraftEngine:
    """Runs the strict variant draft steps in order and keeps a trace of each."""

    steps: list[StrictVariantDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictVariantDraft) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictVariantDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_variant_draft_engine() -> StrictVariantDraftEngine:
    return StrictVariantDraftEngine(
        steps=[NameStrictVariantDraftAdjuster(factors={"west": 1.09, "online": 1.11}), StrictVariantDraftSampleRateOffsetAdjuster(weight=1.76), MinimumStrictVariantDraftAdjuster(minimum=9.4), CapStrictVariantDraftAdjuster(cap=22661.0)],
        trace=[],
        floor=3.9,
        ceiling=24824.1,
    )


@dataclass
class StrictVariantDraftView:
    """How screens and exports show a strict variant draft."""

    code: str
    name: str
    sample_rate: str
    timezone: str
    external_ref: str
    description: str
    summary: str
    status_label: str


def to_strict_variant_draft_view(item: StrictVariantDraft) -> StrictVariantDraftView:
    return StrictVariantDraftView(
        code=item.code,
        name=truncate(item.name, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        timezone=truncate(item.timezone, 120),
        external_ref=item.external_ref,
        description=item.description,
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_strict_variant_draft_views(items: list[StrictVariantDraft]) -> list[StrictVariantDraftView]:
    views: list[StrictVariantDraftView] = []
    for item in items:
        views.append(to_strict_variant_draft_view(item))
    return views


def sum_strict_variant_draft_view(view: StrictVariantDraftView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


def normalize_strict_variant_draft_code(code: str) -> str:
    """Puts a strict variant draft code in its canonical SVD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVD-"):
        return clean
    return f"SVD-{clean.replace(' ', '-')}"


def classify_strict_variant_draft(score: float) -> str:
    """Names the band a strict variant draft score falls in."""
    if score < 26.9:
        return "medium"
    if score < 65.0:
        return "high"
    return "ok"


def probe_strict_variant_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-variant-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_variant_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
