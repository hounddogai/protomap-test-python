"""Rolling guardrail profiles: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_digest.fallback_analysis_digest import (
    FallbackAnalysisDigest,
)
from acme_data.domains.experimentation.analysis.analysis_digest.primary_analysis_agreement import (
    primary_analysis_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingGuardrailProfileStatus(StrEnum):
    """Where a rolling guardrail profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingGuardrailProfile:
    """A rolling guardrail profile as the guardrail team keeps it."""

    code: str
    name: str
    priority: int
    version: int
    country: str
    status: RollingGuardrailProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGuardrailProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingGuardrailProfileStatus) -> bool:
        match self.status:
            case RollingGuardrailProfileStatus.NEW:
                match next_:
                    case RollingGuardrailProfileStatus.QUEUED | RollingGuardrailProfileStatus.RUNNING:
                        return True
                return False
            case RollingGuardrailProfileStatus.QUEUED:
                return next_ == RollingGuardrailProfileStatus.DONE
            case RollingGuardrailProfileStatus.RUNNING:
                match next_:
                    case RollingGuardrailProfileStatus.DONE | RollingGuardrailProfileStatus.FAILED:
                        return True
                return False
            case RollingGuardrailProfileStatus.DONE:
                match next_:
                    case RollingGuardrailProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingGuardrailProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling guardrail profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.version) * float(self.priority), 2)

    def copy(self) -> RollingGuardrailProfile:
        return RollingGuardrailProfile(
            code=self.code,
            name=self.name,
            priority=self.priority,
            version=self.version,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_guardrail_profile(code: str, name: str) -> RollingGuardrailProfile:
    """Starts a rolling guardrail profile in status new."""
    return RollingGuardrailProfile(
        code=code,
        name=name,
        priority=0,
        version=0,
        country="",
        status=RollingGuardrailProfileStatus.NEW,
    )


class RollingGuardrailProfileRule(Protocol):
    """A rule a rolling guardrail profile must pass. Check returns its problems, or none."""

    def check(self, item: RollingGuardrailProfile) -> list[str]: ...


@dataclass
class RollingGuardrailProfileCountryLengthRule:
    max_length: int

    def check(self, item: RollingGuardrailProfile) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGuardrailProfileRequiredCodeRule:
    message: str

    def check(self, item: RollingGuardrailProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailProfileRequiredNameRule:
    message: str

    def check(self, item: RollingGuardrailProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingGuardrailProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class RollingGuardrailProfileValidator:
    """Runs every rule of a rolling guardrail profile."""

    rules: list[RollingGuardrailProfileRule]

    def validate(self, item: RollingGuardrailProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingGuardrailProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGuardrailProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_guardrail_profile_validator() -> RollingGuardrailProfileValidator:
    return RollingGuardrailProfileValidator(
        rules=[RollingGuardrailProfileCountryLengthRule(max_length=80), RollingGuardrailProfileRequiredCodeRule(message="rolling guardrail profile needs a value"), RollingGuardrailProfileRequiredNameRule(message="rolling guardrail profile needs a value"), RollingGuardrailProfileAllowedNameRule(allowed=[])],
    )


class RollingGuardrailProfileStore(Protocol):
    """Keeps rolling guardrail profiles by code."""

    def find(self, code: str) -> RollingGuardrailProfile | None: ...

    def save(self, item: RollingGuardrailProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGuardrailProfile]: ...


@dataclass
class MemoryRollingGuardrailProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGuardrailProfile]
    order: list[str]

    def find(self, code: str) -> RollingGuardrailProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGuardrailProfile) -> None:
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

    def list(self) -> list[RollingGuardrailProfile]:
        out: list[RollingGuardrailProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_guardrail_profile_store() -> RollingGuardrailProfileStore:
    return MemoryRollingGuardrailProfileStore(items={}, order=[])


@dataclass
class CachedRollingGuardrailProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGuardrailProfileStore
    entries: dict[str, RollingGuardrailProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGuardrailProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGuardrailProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGuardrailProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGuardrailProfile]:
        return self.inner.list()


def new_cached_rolling_guardrail_profile_store(
    inner: MemoryRollingGuardrailProfileStore,
    ttl: int,
    clock: Clock,
) -> RollingGuardrailProfileStore:
    return CachedRollingGuardrailProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGuardrailProfileQuery:
    """Selects rolling guardrail profiles. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGuardrailProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGuardrailProfile]) -> list[RollingGuardrailProfile]:
        matched: list[RollingGuardrailProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_guardrail_profiles(
    store: RollingGuardrailProfileStore,
    query: RollingGuardrailProfileQuery,
) -> list[RollingGuardrailProfile]:
    return query.apply(store.list())


class RollingGuardrailProfileStep(Protocol):
    """One step of the rolling guardrail profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingGuardrailProfile, value: float) -> float: ...


@dataclass
class PercentRollingGuardrailProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingGuardrailProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingGuardrailProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingGuardrailProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryRollingGuardrailProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollingGuardrailProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingGuardrailProfileEngine:
    """Runs the rolling guardrail profile steps in order and keeps a trace of each."""

    steps: list[RollingGuardrailProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingGuardrailProfile) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[RollingGuardrailProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_guardrail_profile_engine() -> RollingGuardrailProfileEngine:
    return RollingGuardrailProfileEngine(
        steps=[PercentRollingGuardrailProfileAdjuster(percent=19.6), RoundingRollingGuardrailProfileAdjuster(step=5.0), CountryRollingGuardrailProfileAdjuster(factors={"west": 1.01, "east": 0.89})],
        trace=[],
        floor=3.4,
        ceiling=60935.0,
    )


@dataclass
class RollingGuardrailProfileView:
    """How screens and exports show a rolling guardrail profile."""

    code: str
    name: str
    priority: str
    version_text: str
    country: str
    status_label: str


def to_rolling_guardrail_profile_view(item: RollingGuardrailProfile) -> RollingGuardrailProfileView:
    return RollingGuardrailProfileView(
        code=item.code,
        name=item.name,
        priority=str(item.priority),
        version_text=str(item.version),
        country=truncate(item.country, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_guardrail_profile_views(items: list[RollingGuardrailProfile]) -> list[RollingGuardrailProfileView]:
    views: list[RollingGuardrailProfileView] = []
    for item in items:
        views.append(to_rolling_guardrail_profile_view(item))
    return views


def sum_rolling_guardrail_profile_view(view: RollingGuardrailProfileView) -> float:
    parsed_priority = int(view.priority)
    parsed_version = int(view.version_text)
    return float(parsed_priority) + float(parsed_version)


@dataclass
class RollingGuardrailProfileReport:
    """Totals of rolling guardrail profiles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rolling_guardrail_profile_report(
    title: str,
    items: list[RollingGuardrailProfile],
    clock: Clock,
) -> RollingGuardrailProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingGuardrailProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingGuardrailProfileService:
    """Moves rolling guardrail profiles through their life cycle and keeps a journal of what it did."""

    store: RollingGuardrailProfileStore
    validator: RollingGuardrailProfileValidator
    clock: Clock
    journal: list[str]
    engine: RollingGuardrailProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGuardrailProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGuardrailProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail profile {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_guardrail_profile_service(
    store: RollingGuardrailProfileStore,
    clock: Clock,
) -> RollingGuardrailProfileService:
    return RollingGuardrailProfileService(
        store=store,
        validator=default_rolling_guardrail_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_guardrail_profile_engine(),
    )


def probe_rolling_guardrail_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-guardrail-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rolling_guardrail_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_guardrail_profile(score: float) -> str:
    """Names the band a rolling guardrail profile score falls in."""
    if score < 19.9:
        return "minimal"
    if score < 20.4:
        return "critical"
    if score < 66.6:
        return "ok"
    return "high"


def summarize_fallback_analysis_digests_for_profile(items: list[FallbackAnalysisDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rolling_guardrail_profiles_from_digest(
    items: list[FallbackAnalysisDigest],
) -> list[RollingGuardrailProfile]:
    out: list[RollingGuardrailProfile] = []
    for item in items:
        derived = new_rolling_guardrail_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_rolling_guardrail_profile(item: RollingGuardrailProfile) -> float:
    return primary_analysis_agreement_weight(6, True)
