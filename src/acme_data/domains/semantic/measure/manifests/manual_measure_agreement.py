"""Manual measure agreements: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.pending_entry_preference.cache_entry_bundle import (
    CacheEntryBundle,
    cache_entry_bundle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualMeasureAgreementStatus(StrEnum):
    """Where a manual measure agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualMeasureAgreement:
    """One manual measure agreement, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    active: bool
    budget: float
    limit: int
    external_ref: str
    weight: float
    archived: bool
    margin: float
    watermark: int
    status: ManualMeasureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMeasureAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualMeasureAgreementStatus) -> bool:
        match self.status:
            case ManualMeasureAgreementStatus.PROPOSED:
                match next_:
                    case ManualMeasureAgreementStatus.REJECTED | ManualMeasureAgreementStatus.WITHDRAWN:
                        return True
                return False
            case ManualMeasureAgreementStatus.APPROVED:
                return next_ == ManualMeasureAgreementStatus.WITHDRAWN
            case ManualMeasureAgreementStatus.REJECTED:
                match next_:
                    case ManualMeasureAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMeasureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual measure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(self.budget * float(self.watermark), 2)

    def copy(self) -> ManualMeasureAgreement:
        return ManualMeasureAgreement(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            active=self.active,
            budget=self.budget,
            limit=self.limit,
            external_ref=self.external_ref,
            weight=self.weight,
            archived=self.archived,
            margin=self.margin,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_measure_agreement(code: str, title: str) -> ManualMeasureAgreement:
    """Starts a manual measure agreement in status proposed."""
    return ManualMeasureAgreement(
        code=code,
        title=title,
        reviewer="",
        active=False,
        budget=0.0,
        limit=0,
        external_ref="",
        weight=0.0,
        archived=False,
        margin=0.0,
        watermark=0,
        status=ManualMeasureAgreementStatus.PROPOSED,
    )


class ManualMeasureAgreementRule(Protocol):
    """A rule a manual measure agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualMeasureAgreement) -> list[str]: ...


@dataclass
class ManualMeasureAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualMeasureAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureAgreementReviewerLengthRule:
    max_length: int

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureAgreementLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualMeasureAgreementWeightRangeRule:
    min: float
    max: float

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualMeasureAgreementMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualMeasureAgreement) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ManualMeasureAgreementValidator:
    """Runs every rule of a manual measure agreement."""

    rules: list[ManualMeasureAgreementRule]

    def validate(self, item: ManualMeasureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMeasureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMeasureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_measure_agreement_validator() -> ManualMeasureAgreementValidator:
    return ManualMeasureAgreementValidator(
        rules=[ManualMeasureAgreementCodePrefixRule(prefix="ACM"), ManualMeasureAgreementTitleLengthRule(max_length=16), ManualMeasureAgreementReviewerLengthRule(max_length=32), ManualMeasureAgreementLimitRangeRule(min=255, max=1000), ManualMeasureAgreementWeightRangeRule(min=2.3, max=3437.6), ManualMeasureAgreementMarginRangeRule(min=7.1, max=539.2)],
    )


class ManualMeasureAgreementStore(Protocol):
    """Keeps manual measure agreements by code."""

    def find(self, code: str) -> ManualMeasureAgreement | None: ...

    def save(self, item: ManualMeasureAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMeasureAgreement]: ...


@dataclass
class MemoryManualMeasureAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMeasureAgreement]
    order: list[str]

    def find(self, code: str) -> ManualMeasureAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMeasureAgreement) -> None:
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

    def list(self) -> list[ManualMeasureAgreement]:
        out: list[ManualMeasureAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_measure_agreement_store() -> ManualMeasureAgreementStore:
    return MemoryManualMeasureAgreementStore(items={}, order=[])


@dataclass
class CachedManualMeasureAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMeasureAgreementStore
    entries: dict[str, ManualMeasureAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMeasureAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMeasureAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMeasureAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMeasureAgreement]:
        return self.inner.list()


def new_cached_manual_measure_agreement_store(
    inner: MemoryManualMeasureAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualMeasureAgreementStore:
    return CachedManualMeasureAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMeasureAgreementQuery:
    """Selects manual measure agreements. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMeasureAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMeasureAgreement]) -> list[ManualMeasureAgreement]:
        matched: list[ManualMeasureAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_measure_agreements(
    store: ManualMeasureAgreementStore,
    query: ManualMeasureAgreementQuery,
) -> list[ManualMeasureAgreement]:
    return query.apply(store.list())


class ManualMeasureAgreementAdjuster(Protocol):
    """One step of the manual measure agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float: ...


@dataclass
class RoundingManualMeasureAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualMeasureAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualMeasureAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualMeasureAgreementLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TitleManualMeasureAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualMeasureAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualMeasureAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualMeasureAgreementEngine:
    """Runs the manual measure agreement steps in order and keeps a trace of each."""

    steps: list[ManualMeasureAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualMeasureAgreement) -> float:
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

    def evaluate_all(self, items: list[ManualMeasureAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_measure_agreement_engine(flags: Registry) -> ManualMeasureAgreementEngine:
    return ManualMeasureAgreementEngine(
        steps=[RoundingManualMeasureAgreementAdjuster(step=1.0), MinimumManualMeasureAgreementAdjuster(minimum=27.5), TieredManualMeasureAgreementAdjuster(bounds=[1175.0, 1310.0, 6132.0, 6808.0], rates=[0.94, 1.04, 1.06, 0.92]), ManualMeasureAgreementLimitOffsetAdjuster(weight=1.67), TitleManualMeasureAgreementAdjuster(factors={"south": 1.21, "east": 1.05}), FlaggedManualMeasureAgreementAdjuster(flags=flags, flag="manual-measure-agreement-pending", percent=7.1)],
        trace=[],
        floor=4.0,
        ceiling=4249.3,
    )


@dataclass
class ManualMeasureAgreementView:
    """How screens and exports show a manual measure agreement."""

    code_text: str
    title: str
    reviewer_text: str
    active_text: str
    budget: str
    limit: str
    external_ref: str
    weight: str
    archived: str
    margin_text: str
    watermark: str
    status_label: str


def to_manual_measure_agreement_view(item: ManualMeasureAgreement) -> ManualMeasureAgreementView:
    return ManualMeasureAgreementView(
        code_text=item.code,
        title=item.title,
        reviewer_text=item.reviewer,
        active_text=f"{item.active}",
        budget=format(item.budget, ".2f"),
        limit=str(item.limit),
        external_ref=item.external_ref,
        weight=format(item.weight, ".2f"),
        archived=f"{item.archived}",
        margin_text=format(item.margin, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_manual_measure_agreement_views(items: list[ManualMeasureAgreement]) -> list[ManualMeasureAgreementView]:
    views: list[ManualMeasureAgreementView] = []
    for item in items:
        views.append(to_manual_measure_agreement_view(item))
    return views


def sum_manual_measure_agreement_view(view: ManualMeasureAgreementView) -> float:
    parsed_budget = float(view.budget)
    parsed_limit = int(view.limit)
    parsed_weight = float(view.weight)
    return parsed_budget + float(parsed_limit) + parsed_weight


@dataclass
class ManualMeasureAgreementWorkflow:
    """Moves manual measure agreements through their life cycle and keeps a journal of what it did."""

    store: ManualMeasureAgreementStore
    validator: ManualMeasureAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ManualMeasureAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMeasureAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMeasureAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure agreement {code} not found")
        result = self.engine.price(item)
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


def new_manual_measure_agreement_workflow(
    store: ManualMeasureAgreementStore,
    clock: Clock,
    flags: Registry,
) -> ManualMeasureAgreementWorkflow:
    return ManualMeasureAgreementWorkflow(
        store=store,
        validator=default_manual_measure_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_measure_agreement_engine(flags),
    )


def merge_manual_measure_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_measure_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-measure-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_measure_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_bundles_for_agreement(items: list[CacheEntryBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_measure_agreements_from_bundle(items: list[CacheEntryBundle]) -> list[ManualMeasureAgreement]:
    out: list[ManualMeasureAgreement] = []
    for item in items:
        derived = new_manual_measure_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_manual_measure_agreement(item: ManualMeasureAgreement) -> float:
    return cache_entry_bundle_weight(4, True)
