"""Lenient variant overrides: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_proposal.adaptive_experiment_exception import (
    AdaptiveExperimentException,
)
from acme_data.domains.experimentation.experiment.experiment_proposal.rolling_experiment_proposal import (
    rolling_experiment_proposal_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientVariantOverrideStatus(StrEnum):
    """Where a lenient variant override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientVariantOverride:
    """A lenient variant override as the variant team keeps it."""

    code: str
    title: str
    summary: str
    segment: str
    ratio: float
    revision: int
    drift: float
    external_ref: str
    retries: int
    channel: str
    checksum: str
    status: LenientVariantOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientVariantOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientVariantOverrideStatus) -> bool:
        match self.status:
            case LenientVariantOverrideStatus.REQUESTED:
                return next_ == LenientVariantOverrideStatus.GRANTED or next_ == LenientVariantOverrideStatus.REVOKED
            case LenientVariantOverrideStatus.GRANTED:
                return next_ == LenientVariantOverrideStatus.REVOKED or next_ == LenientVariantOverrideStatus.EXPIRED
            case LenientVariantOverrideStatus.REVOKED:
                match next_:
                    case LenientVariantOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientVariantOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient variant override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'lenient variant override'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.revision) + self.drift, 2)

    def copy(self) -> LenientVariantOverride:
        return LenientVariantOverride(
            code=self.code,
            title=self.title,
            summary=self.summary,
            segment=self.segment,
            ratio=self.ratio,
            revision=self.revision,
            drift=self.drift,
            external_ref=self.external_ref,
            retries=self.retries,
            channel=self.channel,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_variant_override(code: str, title: str) -> LenientVariantOverride:
    """Starts a lenient variant override in status requested."""
    return LenientVariantOverride(
        code=code,
        title=title,
        summary="",
        segment="",
        ratio=0.0,
        revision=0,
        drift=0.0,
        external_ref="",
        retries=0,
        channel="",
        checksum="",
        status=LenientVariantOverrideStatus.REQUESTED,
    )


class LenientVariantOverrideRule(Protocol):
    """A rule a lenient variant override must pass. Check returns its problems, or none."""

    def check(self, item: LenientVariantOverride) -> list[str]: ...


@dataclass
class LenientVariantOverrideRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LenientVariantOverride) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientVariantOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientVariantOverride) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantOverrideRequiredSegmentRule:
    message: str

    def check(self, item: LenientVariantOverride) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantOverrideRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientVariantOverride) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantOverrideRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientVariantOverride) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LenientVariantOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientVariantOverrideValidator:
    """Runs every rule of a lenient variant override."""

    rules: list[LenientVariantOverrideRule]

    def validate(self, item: LenientVariantOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientVariantOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientVariantOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_variant_override_validator() -> LenientVariantOverrideValidator:
    return LenientVariantOverrideValidator(
        rules=[LenientVariantOverrideRetriesRangeRule(min=255, max=86400), LenientVariantOverrideDriftRangeRule(min=3.4, max=4504.6), LenientVariantOverrideRequiredSegmentRule(message="lenient variant override needs an entry"), LenientVariantOverrideRevisionRangeRule(min=32, max=1000), LenientVariantOverrideRatioRangeRule(min=3.6, max=2703.5), LenientVariantOverrideCodePrefixRule(prefix="OPS")],
    )


class LenientVariantOverrideStore(Protocol):
    """Keeps lenient variant overrides by code."""

    def find(self, code: str) -> LenientVariantOverride | None: ...

    def save(self, item: LenientVariantOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientVariantOverride]: ...


@dataclass
class MemoryLenientVariantOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientVariantOverride]
    order: list[str]

    def find(self, code: str) -> LenientVariantOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientVariantOverride) -> None:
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

    def list(self) -> list[LenientVariantOverride]:
        out: list[LenientVariantOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_variant_override_store() -> LenientVariantOverrideStore:
    return MemoryLenientVariantOverrideStore(items={}, order=[])


@dataclass
class CachedLenientVariantOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientVariantOverrideStore
    entries: dict[str, LenientVariantOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientVariantOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientVariantOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientVariantOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientVariantOverride]:
        return self.inner.list()


def new_cached_lenient_variant_override_store(
    inner: MemoryLenientVariantOverrideStore,
    ttl: int,
    clock: Clock,
) -> LenientVariantOverrideStore:
    return CachedLenientVariantOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientVariantOverrideQuery:
    """Selects lenient variant overrides. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientVariantOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientVariantOverride]) -> list[LenientVariantOverride]:
        matched: list[LenientVariantOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_variant_overrides(
    store: LenientVariantOverrideStore,
    query: LenientVariantOverrideQuery,
) -> list[LenientVariantOverride]:
    return query.apply(store.list())


class LenientVariantOverrideFactor(Protocol):
    """One step of the lenient variant override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientVariantOverride, value: float) -> float: ...


@dataclass
class RoundingLenientVariantOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientVariantOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientVariantOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientVariantOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientVariantOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientVariantOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientVariantOverrideRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LenientVariantOverride, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LenientVariantOverrideEngine:
    """Runs the lenient variant override steps in order and keeps a trace of each."""

    steps: list[LenientVariantOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientVariantOverride) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientVariantOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_variant_override_engine() -> LenientVariantOverrideEngine:
    return LenientVariantOverrideEngine(
        steps=[RoundingLenientVariantOverrideAdjuster(step=0.05), CapLenientVariantOverrideAdjuster(cap=27395.0), PercentLenientVariantOverrideAdjuster(percent=19.0), LenientVariantOverrideRetriesOffsetAdjuster(weight=1.4)],
        trace=[],
        floor=4.4,
        ceiling=14868.9,
    )


@dataclass
class LenientVariantOverrideManager:
    """Moves lenient variant overrides through their life cycle and keeps a journal of what it did."""

    store: LenientVariantOverrideStore
    validator: LenientVariantOverrideValidator
    clock: Clock
    journal: list[str]
    engine: LenientVariantOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant override {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientVariantOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientVariantOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient variant override {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_lenient_variant_override_manager(
    store: LenientVariantOverrideStore,
    clock: Clock,
) -> LenientVariantOverrideManager:
    return LenientVariantOverrideManager(
        store=store,
        validator=default_lenient_variant_override_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_variant_override_engine(),
    )


def normalize_lenient_variant_override_code(code: str) -> str:
    """Puts a lenient variant override code in its canonical LVO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVO-"):
        return clean
    return f"LVO-{clean.replace(' ', '-')}"


def lenient_variant_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79063.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_variant_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-variant-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_variant_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_adaptive_experiment_exceptions_for_override(
    items: list[AdaptiveExperimentException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_variant_overrides_from_exception(
    items: list[AdaptiveExperimentException],
) -> list[LenientVariantOverride]:
    out: list[LenientVariantOverride] = []
    for item in items:
        derived = new_lenient_variant_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_lenient_variant_override(item: LenientVariantOverride) -> str:
    return rolling_experiment_proposal_bucket(item.adjusted_value())
