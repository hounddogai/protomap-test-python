"""Default analysis claims: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.policy.variant_score import VariantScore, variant_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultAnalysisClaimStatus(StrEnum):
    """Where a default analysis claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultAnalysisClaim:
    """A default analysis claim. Its code is unique within a tenant."""

    code: str
    title: str
    segment: str
    null_ratio: float
    threshold: float
    window_days: int
    status: DefaultAnalysisClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAnalysisClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultAnalysisClaimStatus) -> bool:
        match self.status:
            case DefaultAnalysisClaimStatus.IDLE:
                match next_:
                    case DefaultAnalysisClaimStatus.READY | DefaultAnalysisClaimStatus.STOPPED:
                        return True
                return False
            case DefaultAnalysisClaimStatus.WARMING:
                match next_:
                    case DefaultAnalysisClaimStatus.DRAINING | DefaultAnalysisClaimStatus.STOPPED:
                        return True
                return False
            case DefaultAnalysisClaimStatus.READY:
                match next_:
                    case DefaultAnalysisClaimStatus.DRAINING:
                        return True
                return False
            case DefaultAnalysisClaimStatus.DRAINING:
                return next_ == DefaultAnalysisClaimStatus.STOPPED
        return False

    def move_to(self, next_: DefaultAnalysisClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default analysis claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(self.null_ratio * float(self.window_days), 2)

    def copy(self) -> DefaultAnalysisClaim:
        return DefaultAnalysisClaim(
            code=self.code,
            title=self.title,
            segment=self.segment,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_analysis_claim(code: str, title: str) -> DefaultAnalysisClaim:
    """Starts a default analysis claim in status idle."""
    return DefaultAnalysisClaim(
        code=code,
        title=title,
        segment="",
        null_ratio=0.0,
        threshold=0.0,
        window_days=0,
        status=DefaultAnalysisClaimStatus.IDLE,
    )


class DefaultAnalysisClaimRule(Protocol):
    """A rule a default analysis claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAnalysisClaim) -> list[str]: ...


@dataclass
class DefaultAnalysisClaimCodePrefixRule:
    prefix: str

    def check(self, item: DefaultAnalysisClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultAnalysisClaimRequiredTitleRule:
    message: str

    def check(self, item: DefaultAnalysisClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAnalysisClaimWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultAnalysisClaim) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultAnalysisClaimNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultAnalysisClaim) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultAnalysisClaimValidator:
    """Runs every rule of a default analysis claim."""

    rules: list[DefaultAnalysisClaimRule]

    def validate(self, item: DefaultAnalysisClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultAnalysisClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAnalysisClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_analysis_claim_validator() -> DefaultAnalysisClaimValidator:
    return DefaultAnalysisClaimValidator(
        rules=[DefaultAnalysisClaimCodePrefixRule(prefix="OPS"), DefaultAnalysisClaimRequiredTitleRule(message="default analysis claim needs this field"), DefaultAnalysisClaimWindowDaysRangeRule(min=1000, max=1000), DefaultAnalysisClaimNullRatioRangeRule(min=7.0, max=4897.4)],
    )


class DefaultAnalysisClaimStore(Protocol):
    """Keeps default analysis claims by code."""

    def find(self, code: str) -> DefaultAnalysisClaim | None: ...

    def save(self, item: DefaultAnalysisClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAnalysisClaim]: ...


@dataclass
class MemoryDefaultAnalysisClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAnalysisClaim]
    order: list[str]

    def find(self, code: str) -> DefaultAnalysisClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAnalysisClaim) -> None:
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

    def list(self) -> list[DefaultAnalysisClaim]:
        out: list[DefaultAnalysisClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_analysis_claim_store() -> DefaultAnalysisClaimStore:
    return MemoryDefaultAnalysisClaimStore(items={}, order=[])


@dataclass
class CachedDefaultAnalysisClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAnalysisClaimStore
    entries: dict[str, DefaultAnalysisClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAnalysisClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAnalysisClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAnalysisClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAnalysisClaim]:
        return self.inner.list()


def new_cached_default_analysis_claim_store(
    inner: MemoryDefaultAnalysisClaimStore,
    ttl: int,
    clock: Clock,
) -> DefaultAnalysisClaimStore:
    return CachedDefaultAnalysisClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAnalysisClaimQuery:
    """Selects default analysis claims. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAnalysisClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAnalysisClaim]) -> list[DefaultAnalysisClaim]:
        matched: list[DefaultAnalysisClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_analysis_claims(
    store: DefaultAnalysisClaimStore,
    query: DefaultAnalysisClaimQuery,
) -> list[DefaultAnalysisClaim]:
    return query.apply(store.list())


class DefaultAnalysisClaimStep(Protocol):
    """One step of the default analysis claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAnalysisClaim, value: float) -> float: ...


@dataclass
class DefaultAnalysisClaimWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: DefaultAnalysisClaim, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PercentDefaultAnalysisClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAnalysisClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultAnalysisClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultAnalysisClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultAnalysisClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultAnalysisClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultAnalysisClaimEngine:
    """Runs the default analysis claim steps in order and keeps a trace of each."""

    steps: list[DefaultAnalysisClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultAnalysisClaim) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAnalysisClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_analysis_claim_engine() -> DefaultAnalysisClaimEngine:
    return DefaultAnalysisClaimEngine(
        steps=[DefaultAnalysisClaimWindowDaysOffsetAdjuster(weight=0.64), PercentDefaultAnalysisClaimAdjuster(percent=-19.6), RoundingDefaultAnalysisClaimAdjuster(step=0.25), TieredDefaultAnalysisClaimAdjuster(bounds=[2690.0, 5003.0, 7688.0, 8290.0], rates=[0.85, 0.98, 1.1, 0.82])],
        trace=[],
        floor=2.5,
        ceiling=83630.6,
    )


@dataclass
class DefaultAnalysisClaimManager:
    """Moves default analysis claims through their life cycle and keeps a journal of what it did."""

    store: DefaultAnalysisClaimStore
    validator: DefaultAnalysisClaimValidator
    clock: Clock
    journal: list[str]
    engine: DefaultAnalysisClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default analysis claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAnalysisClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default analysis claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAnalysisClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default analysis claim {code} not found")
        result = self.engine.compute(item)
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


def new_default_analysis_claim_manager(
    store: DefaultAnalysisClaimStore,
    clock: Clock,
) -> DefaultAnalysisClaimManager:
    return DefaultAnalysisClaimManager(
        store=store,
        validator=default_default_analysis_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_default_analysis_claim_engine(),
    )


def merge_default_analysis_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_analysis_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-analysis-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_variant_scores_for_claim(items: list[VariantScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_default_analysis_claims_from_score(items: list[VariantScore]) -> list[DefaultAnalysisClaim]:
    out: list[DefaultAnalysisClaim] = []
    for item in items:
        derived = new_default_analysis_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_default_analysis_claim(item: DefaultAnalysisClaim) -> float:
    return variant_score_weight(1, True)
