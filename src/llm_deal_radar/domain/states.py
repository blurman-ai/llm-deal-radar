from enum import StrEnum


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class SourceCheckState(StrEnum):
    PENDING = "pending"
    FETCHING = "fetching"
    OK = "ok"
    UNCHANGED = "unchanged"
    FAILED = "failed"


class SourceState(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    RETIRED = "retired"


class AssertionState(StrEnum):
    EXTRACTED = "extracted"
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


class TriggerKind(StrEnum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"


class SourceKind(StrEnum):
    CATALOG = "catalog"
    PRICING_PAGE = "pricing_page"
    FEED = "feed"
    SEARCH = "search"


class EvidenceKind(StrEnum):
    DOCUMENTATION = "documentation"
    SMOKE_TEST = "smoke_test"


class ExplorationArmKind(StrEnum):
    SEARCH_QUERY = "search_query"
    PAGE_URL = "page_url"
    FEED_LEAD = "feed_lead"


class ExplorationArmOrigin(StrEnum):
    MANUAL_GRID = "manual_grid"
    LLM_PLANNER = "llm_planner"
    SNOWBALL_MODEL = "snowball_model"
    SNOWBALL_LINK = "snowball_link"
    LEAD_REGISTRY = "lead_registry"


class ExplorationArmState(StrEnum):
    PROPOSED = "proposed"
    PROBING = "probing"
    MEASURED = "measured"
    FAILED = "failed"
    RETIRED = "retired"


class ExplorationTrialState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED_BUDGET = "skipped_budget"


class EvidenceLinkKind(StrEnum):
    PRICING = "pricing"
    BLOG = "blog"
    PROMO = "promo"
    AGGREGATOR = "aggregator"
    OTHER = "other"


class FailureCode(StrEnum):
    TIMEOUT = "timeout"
    HTTP_429 = "http_429"
    HTTP_ERROR = "http_error"
    PARSE_ERROR = "parse_error"
    BLOCKED = "blocked"
    BUDGET_EXCEEDED = "budget_exceeded"
    RUN_ALREADY_ACTIVE = "run_already_active"
    INVALID_TRANSITION = "invalid_transition"
    INTERNAL_ERROR = "internal_error"
    MODEL_NETWORK = "model_network"
    MODEL_AUTH = "model_auth"
    MODEL_NO_BALANCE = "model_no_balance"
    MODEL_RATE_LIMITED = "model_rate_limited"
    MODEL_BAD_JSON = "model_bad_json"
    MODEL_EMPTY = "model_empty"
    MODEL_ERROR = "model_error"
    SEARCH_NETWORK = "search_network"
    SEARCH_RATE_LIMITED = "search_rate_limited"
    SEARCH_ERROR = "search_error"
    FETCH_EMPTY_TEXT = "fetch_empty_text"


RUN_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    RunState.QUEUED: frozenset({RunState.RUNNING}),
    RunState.RUNNING: frozenset({RunState.SUCCEEDED, RunState.PARTIAL, RunState.FAILED}),
    RunState.SUCCEEDED: frozenset(),
    RunState.PARTIAL: frozenset(),
    RunState.FAILED: frozenset(),
}

SOURCE_CHECK_TRANSITIONS: dict[SourceCheckState, frozenset[SourceCheckState]] = {
    SourceCheckState.PENDING: frozenset({SourceCheckState.FETCHING}),
    SourceCheckState.FETCHING: frozenset(
        {SourceCheckState.OK, SourceCheckState.UNCHANGED, SourceCheckState.FAILED}
    ),
    SourceCheckState.OK: frozenset(),
    SourceCheckState.UNCHANGED: frozenset(),
    SourceCheckState.FAILED: frozenset(),
}

SOURCE_TRANSITIONS: dict[SourceState, frozenset[SourceState]] = {
    SourceState.CANDIDATE: frozenset({SourceState.ACTIVE, SourceState.RETIRED}),
    SourceState.ACTIVE: frozenset({SourceState.RETIRED}),
    SourceState.RETIRED: frozenset(),
}

ASSERTION_TRANSITIONS: dict[AssertionState, frozenset[AssertionState]] = {
    AssertionState.EXTRACTED: frozenset({AssertionState.VERIFIED, AssertionState.UNVERIFIED}),
    AssertionState.VERIFIED: frozenset(),
    AssertionState.UNVERIFIED: frozenset(),
}

EXPLORATION_ARM_TRANSITIONS: dict[ExplorationArmState, frozenset[ExplorationArmState]] = {
    ExplorationArmState.PROPOSED: frozenset(
        {ExplorationArmState.PROBING, ExplorationArmState.RETIRED}
    ),
    ExplorationArmState.PROBING: frozenset(
        {ExplorationArmState.MEASURED, ExplorationArmState.FAILED}
    ),
    ExplorationArmState.MEASURED: frozenset(
        {ExplorationArmState.PROBING, ExplorationArmState.RETIRED}
    ),
    ExplorationArmState.FAILED: frozenset(
        {ExplorationArmState.PROBING, ExplorationArmState.RETIRED}
    ),
    ExplorationArmState.RETIRED: frozenset(),
}

EXPLORATION_TRIAL_TRANSITIONS: dict[ExplorationTrialState, frozenset[ExplorationTrialState]] = {
    ExplorationTrialState.QUEUED: frozenset(
        {
            ExplorationTrialState.RUNNING,
            ExplorationTrialState.FAILED,
            ExplorationTrialState.SKIPPED_BUDGET,
        }
    ),
    ExplorationTrialState.RUNNING: frozenset(
        {ExplorationTrialState.SUCCEEDED, ExplorationTrialState.FAILED}
    ),
    ExplorationTrialState.SUCCEEDED: frozenset(),
    ExplorationTrialState.FAILED: frozenset(),
    ExplorationTrialState.SKIPPED_BUDGET: frozenset(),
}

EXPLORATION_TRIAL_MEASURED_STATES = frozenset(
    {ExplorationTrialState.SUCCEEDED, ExplorationTrialState.FAILED}
)
EXPLORATION_TRIAL_TERMINAL_STATES = frozenset(
    {
        ExplorationTrialState.SUCCEEDED,
        ExplorationTrialState.FAILED,
        ExplorationTrialState.SKIPPED_BUDGET,
    }
)


def run_transition_allowed(current: RunState, target: RunState) -> bool:
    return target in RUN_TRANSITIONS[current]


def source_check_transition_allowed(current: SourceCheckState, target: SourceCheckState) -> bool:
    return target in SOURCE_CHECK_TRANSITIONS[current]


def source_transition_allowed(current: SourceState, target: SourceState) -> bool:
    return target in SOURCE_TRANSITIONS[current]


def assertion_transition_allowed(current: AssertionState, target: AssertionState) -> bool:
    return target in ASSERTION_TRANSITIONS[current]


def exploration_arm_transition_allowed(
    current: ExplorationArmState, target: ExplorationArmState
) -> bool:
    return target in EXPLORATION_ARM_TRANSITIONS[current]


def exploration_trial_transition_allowed(
    current: ExplorationTrialState, target: ExplorationTrialState
) -> bool:
    return target in EXPLORATION_TRIAL_TRANSITIONS[current]


# версия промпта извлечения — входит в хэш страницы, смена переизвлекает
PROMPT_VERSION = "v4"
