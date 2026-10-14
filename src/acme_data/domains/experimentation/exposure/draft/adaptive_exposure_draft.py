"""Adaptive exposure drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveExposureDraftStatus(StrEnum):
    """Where a adaptive exposure draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveExposureDraft:
    """One adaptive exposure draft, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    external_ref: str
    title: str
    score: float
    status: AdaptiveExposureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureDraftStatus) -> bool:
        match self.status:
            case AdaptiveExposureDraftStatus.CREATED:
                return next_ == AdaptiveExposureDraftStatus.RETIRED
            case AdaptiveExposureDraftStatus.VALIDATED:
                match next_:
                    case AdaptiveExposureDraftStatus.RETIRED:
                        return True
                return False
            case AdaptiveExposureDraftStatus.PUBLISHED:
                match next_:
                    case AdaptiveExposureDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExposureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive exposure draft'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AdaptiveExposureDraft:
        return AdaptiveExposureDraft(
            code=self.code,
            label=self.label,
            name=self.name,
            external_ref=self.external_ref,
            title=self.title,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_exposure_draft(code: str, label: str) -> AdaptiveExposureDraft:
    """Starts a adaptive exposure draft in status created."""
    return AdaptiveExposureDraft(
        code=code,
        label=label,
        name="",
        external_ref="",
        title="",
        score=0.0,
        status=AdaptiveExposureDraftStatus.CREATED,
    )


class AdaptiveExposureDraftRule(Protocol):
    """A rule a adaptive exposure draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureDraft) -> list[str]: ...


@dataclass
class AdaptiveExposureDraftNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureDraftCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class AdaptiveExposureDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureDraftRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureDraftRequiredNameRule:
    message: str

    def check(self, item: AdaptiveExposureDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureDraftValidator:
    """Runs every rule of a adaptive exposure draft."""

    rules: list[AdaptiveExposureDraftRule]

    def validate(self, item: AdaptiveExposureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExposureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_draft_validator() -> AdaptiveExposureDraftValidator:
    return AdaptiveExposureDraftValidator(
        rules=[AdaptiveExposureDraftNameLengthRule(max_length=16), AdaptiveExposureDraftCodeLengthRule(max_length=32), AdaptiveExposureDraftAllowedTitleRule(allowed=["rolling"]), AdaptiveExposureDraftExternalRefLengthRule(max_length=16), AdaptiveExposureDraftRequiredLabelRule(message="adaptive exposure draft needs an entry"), AdaptiveExposureDraftRequiredNameRule(message="adaptive exposure draft needs a value")],
    )


class AdaptiveExposureDraftStore(Protocol):
    """Keeps adaptive exposure drafts by code."""

    def find(self, code: str) -> AdaptiveExposureDraft | None: ...

    def save(self, item: AdaptiveExposureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExposureDraft]: ...


@dataclass
class MemoryAdaptiveExposureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExposureDraft]
    order: list[str]

    def find(self, code: str) -> AdaptiveExposureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExposureDraft) -> None:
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

    def list(self) -> list[AdaptiveExposureDraft]:
        out: list[AdaptiveExposureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_exposure_draft_store() -> AdaptiveExposureDraftStore:
    return MemoryAdaptiveExposureDraftStore(items={}, order=[])


@dataclass
class CachedAdaptiveExposureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExposureDraftStore
    entries: dict[str, AdaptiveExposureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExposureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExposureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExposureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExposureDraft]:
        return self.inner.list()


def new_cached_adaptive_exposure_draft_store(
    inner: MemoryAdaptiveExposureDraftStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExposureDraftStore:
    return CachedAdaptiveExposureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExposureDraftQuery:
    """Selects adaptive exposure drafts. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExposureDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExposureDraft]) -> list[AdaptiveExposureDraft]:
        matched: list[AdaptiveExposureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_exposure_drafts(
    store: AdaptiveExposureDraftStore,
    query: AdaptiveExposureDraftQuery,
) -> list[AdaptiveExposureDraft]:
    return query.apply(store.list())


class AdaptiveExposureDraftAdjuster(Protocol):
    """One step of the adaptive exposure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float: ...


@dataclass
class CapAdaptiveExposureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveExposureDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveExposureDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveExposureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveExposureDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveExposureDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExposureDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExposureDraftEngine:
    """Runs the adaptive exposure draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveExposureDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExposureDraft) -> float:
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

    def evaluate_all(self, items: list[AdaptiveExposureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_exposure_draft_engine(flags: Registry) -> AdaptiveExposureDraftEngine:
    return AdaptiveExposureDraftEngine(
        steps=[CapAdaptiveExposureDraftAdjuster(cap=6099.0), TieredAdaptiveExposureDraftAdjuster(bounds=[3231.0, 3322.0, 6898.0, 7955.0], rates=[0.93, 1.01, 1.12, 1.04]), MinimumAdaptiveExposureDraftAdjuster(minimum=8.4), PercentAdaptiveExposureDraftAdjuster(percent=0.9), RoundingAdaptiveExposureDraftAdjuster(step=5.0), FlaggedAdaptiveExposureDraftAdjuster(flags=flags, flag="adaptive-exposure-draft-regional", percent=2.4)],
        trace=[],
        floor=0.2,
        ceiling=43045.6,
    )


@dataclass
class AdaptiveExposureDraftReport:
    """Totals of adaptive exposure drafts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_exposure_draft_report(
    title: str,
    items: list[AdaptiveExposureDraft],
    clock: Clock,
) -> AdaptiveExposureDraftReport:
    groups: dict[str, list[AdaptiveExposureDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExposureDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveExposureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveExposureDraftWorkflow:
    """Moves adaptive exposure drafts through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExposureDraftStore
    validator: AdaptiveExposureDraftValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExposureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExposureDraftStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExposureDraftStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure draft {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_exposure_draft_workflow(
    store: AdaptiveExposureDraftStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExposureDraftWorkflow:
    return AdaptiveExposureDraftWorkflow(
        store=store,
        validator=default_adaptive_exposure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_exposure_draft_engine(flags),
    )


def adaptive_exposure_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_adaptive_exposure_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_exposure_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_adaptive_exposure_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-exposure-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
