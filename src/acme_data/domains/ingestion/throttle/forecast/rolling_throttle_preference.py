"""Rolling throttle preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingThrottlePreferenceStatus(StrEnum):
    """Where a rolling throttle preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingThrottlePreference:
    """The record of a rolling throttle preference and its current status."""

    code: str
    name: str
    model_id: str
    ceiling: float
    label: str
    rate: float
    active: bool
    budget: float
    drift: float
    status: RollingThrottlePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingThrottlePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingThrottlePreferenceStatus) -> bool:
        match self.status:
            case RollingThrottlePreferenceStatus.OPEN:
                match next_:
                    case RollingThrottlePreferenceStatus.RESOLVED:
                        return True
                return False
            case RollingThrottlePreferenceStatus.IN_REVIEW:
                match next_:
                    case RollingThrottlePreferenceStatus.REOPENED | RollingThrottlePreferenceStatus.ARCHIVED:
                        return True
                return False
            case RollingThrottlePreferenceStatus.RESOLVED:
                match next_:
                    case RollingThrottlePreferenceStatus.REOPENED:
                        return True
                return False
            case RollingThrottlePreferenceStatus.REOPENED:
                match next_:
                    case RollingThrottlePreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingThrottlePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling throttle preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling throttle preference'} {self.code}"

    def effective_total(self) -> float:
        return round(self.rate + self.budget, 2)

    def copy(self) -> RollingThrottlePreference:
        return RollingThrottlePreference(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            ceiling=self.ceiling,
            label=self.label,
            rate=self.rate,
            active=self.active,
            budget=self.budget,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_throttle_preference(code: str, name: str) -> RollingThrottlePreference:
    """Starts a rolling throttle preference in status open."""
    return RollingThrottlePreference(
        code=code,
        name=name,
        model_id="",
        ceiling=0.0,
        label="",
        rate=0.0,
        active=False,
        budget=0.0,
        drift=0.0,
        status=RollingThrottlePreferenceStatus.OPEN,
    )


class RollingThrottlePreferenceRule(Protocol):
    """A rule a rolling throttle preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingThrottlePreference) -> list[str]: ...


@dataclass
class RollingThrottlePreferenceLabelLengthRule:
    max_length: int

    def check(self, item: RollingThrottlePreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottlePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: RollingThrottlePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingThrottlePreferenceRequiredNameRule:
    message: str

    def check(self, item: RollingThrottlePreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingThrottlePreferenceBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RollingThrottlePreference) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RollingThrottlePreferenceModelIdLengthRule:
    max_length: int

    def check(self, item: RollingThrottlePreference) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottlePreferenceDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingThrottlePreference) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RollingThrottlePreferenceValidator:
    """Runs every rule of a rolling throttle preference."""

    rules: list[RollingThrottlePreferenceRule]

    def validate(self, item: RollingThrottlePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingThrottlePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingThrottlePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_throttle_preference_validator() -> RollingThrottlePreferenceValidator:
    return RollingThrottlePreferenceValidator(
        rules=[RollingThrottlePreferenceLabelLengthRule(max_length=1000), RollingThrottlePreferenceCodePrefixRule(prefix="REF"), RollingThrottlePreferenceRequiredNameRule(message="rolling throttle preference needs an entry"), RollingThrottlePreferenceBudgetRangeRule(min=5.1, max=4463.5), RollingThrottlePreferenceModelIdLengthRule(max_length=255), RollingThrottlePreferenceDriftRangeRule(min=8.6, max=4220.2)],
    )


class RollingThrottlePreferenceStore(Protocol):
    """Keeps rolling throttle preferences by code."""

    def find(self, code: str) -> RollingThrottlePreference | None: ...

    def save(self, item: RollingThrottlePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingThrottlePreference]: ...


@dataclass
class MemoryRollingThrottlePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingThrottlePreference]
    order: list[str]

    def find(self, code: str) -> RollingThrottlePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingThrottlePreference) -> None:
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

    def list(self) -> list[RollingThrottlePreference]:
        out: list[RollingThrottlePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_throttle_preference_store() -> RollingThrottlePreferenceStore:
    return MemoryRollingThrottlePreferenceStore(items={}, order=[])


@dataclass
class CachedRollingThrottlePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingThrottlePreferenceStore
    entries: dict[str, RollingThrottlePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingThrottlePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingThrottlePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingThrottlePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingThrottlePreference]:
        return self.inner.list()


def new_cached_rolling_throttle_preference_store(
    inner: MemoryRollingThrottlePreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollingThrottlePreferenceStore:
    return CachedRollingThrottlePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingThrottlePreferenceQuery:
    """Selects rolling throttle preferences. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingThrottlePreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingThrottlePreference]) -> list[RollingThrottlePreference]:
        matched: list[RollingThrottlePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_throttle_preferences(
    store: RollingThrottlePreferenceStore,
    query: RollingThrottlePreferenceQuery,
) -> list[RollingThrottlePreference]:
    return query.apply(store.list())


class RollingThrottlePreferenceAdjuster(Protocol):
    """One step of the rolling throttle preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingThrottlePreference, value: float) -> float: ...


@dataclass
class TieredRollingThrottlePreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingThrottlePreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingThrottlePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingThrottlePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingThrottlePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingThrottlePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingThrottlePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingThrottlePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingThrottlePreferenceEngine:
    """Runs the rolling throttle preference steps in order and keeps a trace of each."""

    steps: list[RollingThrottlePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingThrottlePreference) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RollingThrottlePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_throttle_preference_engine() -> RollingThrottlePreferenceEngine:
    return RollingThrottlePreferenceEngine(
        steps=[TieredRollingThrottlePreferenceAdjuster(bounds=[1527.0, 7669.0], rates=[1.16, 0.81]), PercentRollingThrottlePreferenceAdjuster(percent=1.3), RoundingRollingThrottlePreferenceAdjuster(step=0.1), MinimumRollingThrottlePreferenceAdjuster(minimum=17.5)],
        trace=[],
        floor=0.7,
        ceiling=2393.6,
    )


@dataclass
class RollingThrottlePreferenceView:
    """How screens and exports show a rolling throttle preference."""

    code_text: str
    name_text: str
    model_id: str
    ceiling_text: str
    label: str
    rate: str
    active: str
    budget_text: str
    drift_text: str
    status_label: str


def to_rolling_throttle_preference_view(item: RollingThrottlePreference) -> RollingThrottlePreferenceView:
    return RollingThrottlePreferenceView(
        code_text=item.code,
        name_text=item.name,
        model_id=truncate(item.model_id, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        label=item.label,
        rate=format(item.rate, ".2f"),
        active=f"{item.active}",
        budget_text=format(item.budget, ".2f"),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_throttle_preference_views(
    items: list[RollingThrottlePreference],
) -> list[RollingThrottlePreferenceView]:
    views: list[RollingThrottlePreferenceView] = []
    for item in items:
        views.append(to_rolling_throttle_preference_view(item))
    return views


def sum_rolling_throttle_preference_view(view: RollingThrottlePreferenceView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_rate = float(view.rate)
    parsed_budget = float(view.budget_text)
    return parsed_ceiling + parsed_rate + parsed_budget


@dataclass
class RollingThrottlePreferenceReport:
    """Totals of rolling throttle preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_throttle_preference_report(
    title: str,
    items: list[RollingThrottlePreference],
    clock: Clock,
) -> RollingThrottlePreferenceReport:
    groups: dict[str, list[RollingThrottlePreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingThrottlePreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RollingThrottlePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingThrottlePreferenceWorkflow:
    """Moves rolling throttle preferences through their life cycle and keeps a journal of what it did."""

    store: RollingThrottlePreferenceStore
    validator: RollingThrottlePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: RollingThrottlePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingThrottlePreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingThrottlePreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling throttle preference {code} not found")
        result = self.engine.compute(item)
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


def new_rolling_throttle_preference_workflow(
    store: RollingThrottlePreferenceStore,
    clock: Clock,
) -> RollingThrottlePreferenceWorkflow:
    return RollingThrottlePreferenceWorkflow(
        store=store,
        validator=default_rolling_throttle_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_throttle_preference_engine(),
    )


def normalize_rolling_throttle_preference_code(code: str) -> str:
    """Puts a rolling throttle preference code in its canonical RTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTP-"):
        return clean
    return f"RTP-{clean.replace(' ', '-')}"


def merge_rolling_throttle_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_throttle_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-throttle-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
