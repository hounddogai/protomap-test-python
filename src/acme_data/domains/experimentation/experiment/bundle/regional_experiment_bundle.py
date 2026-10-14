"""Regional experiment bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.plan.lenient_guardrail_rollup import (
    classify_lenient_guardrail_rollup,
)
from acme_data.domains.experimentation.guardrail.plan.strict_guardrail_plan import StrictGuardrailPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalExperimentBundleStatus(StrEnum):
    """Where a regional experiment bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalExperimentBundle:
    """The record of a regional experiment bundle and its current status."""

    code: str
    label: str
    title: str
    batch_size: int
    duration_minutes: int
    attempts: int
    threshold: float
    phone: str
    version: int
    job_id: str
    status: RegionalExperimentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExperimentBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalExperimentBundleStatus) -> bool:
        match self.status:
            case RegionalExperimentBundleStatus.OPEN:
                match next_:
                    case RegionalExperimentBundleStatus.ARCHIVED:
                        return True
                return False
            case RegionalExperimentBundleStatus.IN_REVIEW:
                return next_ == RegionalExperimentBundleStatus.REOPENED
            case RegionalExperimentBundleStatus.RESOLVED:
                return next_ == RegionalExperimentBundleStatus.ARCHIVED
            case RegionalExperimentBundleStatus.REOPENED:
                return next_ == RegionalExperimentBundleStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalExperimentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional experiment bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.version) + float(self.attempts), 2)

    def copy(self) -> RegionalExperimentBundle:
        return RegionalExperimentBundle(
            code=self.code,
            label=self.label,
            title=self.title,
            batch_size=self.batch_size,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            threshold=self.threshold,
            phone=self.phone,
            version=self.version,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_experiment_bundle(code: str, label: str) -> RegionalExperimentBundle:
    """Starts a regional experiment bundle in status open."""
    return RegionalExperimentBundle(
        code=code,
        label=label,
        title="",
        batch_size=0,
        duration_minutes=0,
        attempts=0,
        threshold=0.0,
        phone="",
        version=0,
        job_id="",
        status=RegionalExperimentBundleStatus.OPEN,
    )


class RegionalExperimentBundleRule(Protocol):
    """A rule a regional experiment bundle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExperimentBundle) -> list[str]: ...


@dataclass
class RegionalExperimentBundleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExperimentBundleCodePrefixRule:
    prefix: str

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalExperimentBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExperimentBundleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RegionalExperimentBundleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExperimentBundleRequiredPhoneRule:
    message: str

    def check(self, item: RegionalExperimentBundle) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExperimentBundleValidator:
    """Runs every rule of a regional experiment bundle."""

    rules: list[RegionalExperimentBundleRule]

    def validate(self, item: RegionalExperimentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalExperimentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExperimentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_experiment_bundle_validator() -> RegionalExperimentBundleValidator:
    return RegionalExperimentBundleValidator(
        rules=[RegionalExperimentBundleLabelLengthRule(max_length=32), RegionalExperimentBundleCodePrefixRule(prefix="X"), RegionalExperimentBundleThresholdRangeRule(min=4.3, max=683.0), RegionalExperimentBundleBatchSizeRangeRule(min=32, max=64), RegionalExperimentBundleAttemptsRangeRule(min=120, max=1000), RegionalExperimentBundleRequiredPhoneRule(message="regional experiment bundle needs a value")],
    )


class RegionalExperimentBundleStore(Protocol):
    """Keeps regional experiment bundles by code."""

    def find(self, code: str) -> RegionalExperimentBundle | None: ...

    def save(self, item: RegionalExperimentBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExperimentBundle]: ...


@dataclass
class MemoryRegionalExperimentBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExperimentBundle]
    order: list[str]

    def find(self, code: str) -> RegionalExperimentBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExperimentBundle) -> None:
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

    def list(self) -> list[RegionalExperimentBundle]:
        out: list[RegionalExperimentBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_experiment_bundle_store() -> RegionalExperimentBundleStore:
    return MemoryRegionalExperimentBundleStore(items={}, order=[])


@dataclass
class CachedRegionalExperimentBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExperimentBundleStore
    entries: dict[str, RegionalExperimentBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExperimentBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExperimentBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExperimentBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExperimentBundle]:
        return self.inner.list()


def new_cached_regional_experiment_bundle_store(
    inner: MemoryRegionalExperimentBundleStore,
    ttl: int,
    clock: Clock,
) -> RegionalExperimentBundleStore:
    return CachedRegionalExperimentBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExperimentBundleQuery:
    """Selects regional experiment bundles. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExperimentBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExperimentBundle]) -> list[RegionalExperimentBundle]:
        matched: list[RegionalExperimentBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_experiment_bundles(
    store: RegionalExperimentBundleStore,
    query: RegionalExperimentBundleQuery,
) -> list[RegionalExperimentBundle]:
    return query.apply(store.list())


class RegionalExperimentBundleStep(Protocol):
    """One step of the regional experiment bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExperimentBundle, value: float) -> float: ...


@dataclass
class PercentRegionalExperimentBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalExperimentBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalExperimentBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalExperimentBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalExperimentBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExperimentBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalExperimentBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExperimentBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalExperimentBundleEngine:
    """Runs the regional experiment bundle steps in order and keeps a trace of each."""

    steps: list[RegionalExperimentBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalExperimentBundle) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[RegionalExperimentBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_experiment_bundle_engine(flags: Registry) -> RegionalExperimentBundleEngine:
    return RegionalExperimentBundleEngine(
        steps=[PercentRegionalExperimentBundleAdjuster(percent=23.5), RoundingRegionalExperimentBundleAdjuster(step=0.5), FlaggedRegionalExperimentBundleAdjuster(flags=flags, flag="regional-experiment-bundle-strict", percent=9.7), CapRegionalExperimentBundleAdjuster(cap=14617.0)],
        trace=[],
        floor=0.1,
        ceiling=36666.5,
    )


@dataclass
class RegionalExperimentBundleView:
    """How screens and exports show a regional experiment bundle."""

    code: str
    label: str
    title_text: str
    batch_size: str
    duration_minutes: str
    attempts_text: str
    threshold: str
    phone: str
    version_text: str
    job_id: str
    status_label: str


def to_regional_experiment_bundle_view(item: RegionalExperimentBundle) -> RegionalExperimentBundleView:
    return RegionalExperimentBundleView(
        code=truncate(item.code, 120),
        label=item.label,
        title_text=item.title,
        batch_size=str(item.batch_size),
        duration_minutes=str(item.duration_minutes),
        attempts_text=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        phone=truncate(item.phone, 80),
        version_text=str(item.version),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_experiment_bundle_views(
    items: list[RegionalExperimentBundle],
) -> list[RegionalExperimentBundleView]:
    views: list[RegionalExperimentBundleView] = []
    for item in items:
        views.append(to_regional_experiment_bundle_view(item))
    return views


def sum_regional_experiment_bundle_view(view: RegionalExperimentBundleView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_batch_size) + float(parsed_duration_minutes) + float(parsed_attempts)


@dataclass
class RegionalExperimentBundleCoordinator:
    """Moves regional experiment bundles through their life cycle and keeps a journal of what it did."""

    store: RegionalExperimentBundleStore
    validator: RegionalExperimentBundleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalExperimentBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional experiment bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalExperimentBundleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional experiment bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalExperimentBundleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional experiment bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_regional_experiment_bundle_coordinator(
    store: RegionalExperimentBundleStore,
    clock: Clock,
    flags: Registry,
) -> RegionalExperimentBundleCoordinator:
    return RegionalExperimentBundleCoordinator(
        store=store,
        validator=default_regional_experiment_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_experiment_bundle_engine(flags),
    )


def classify_regional_experiment_bundle(score: float) -> str:
    """Names the band a regional experiment bundle score falls in."""
    if score < 32.5:
        return "high"
    if score < 72.1:
        return "watch"
    if score < 80.7:
        return "ok"
    if score < 83.0:
        return "medium"
    return "elevated"


def merge_regional_experiment_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_guardrail_plans_for_bundle(items: list[StrictGuardrailPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_experiment_bundles_from_plan(
    items: list[StrictGuardrailPlan],
) -> list[RegionalExperimentBundle]:
    out: list[RegionalExperimentBundle] = []
    for item in items:
        derived = new_regional_experiment_bundle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_regional_experiment_bundle(item: RegionalExperimentBundle) -> str:
    return classify_lenient_guardrail_rollup(item.projected_total())
