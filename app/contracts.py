"""Core CLI JSON shapes. Extra evidence fields may be added by individual workflows."""
from typing import Annotated, Any, Literal, NotRequired, Required, TypedDict

Executor = Literal['queued', 'starting', 'running', 'completed', 'error', 'failed', 'cancelled',
                   'timed_out', 'stalled', 'cancellation_requested']
GameResult = Literal['unknown', 'unverified', 'full_clear', 'partial_clear', 'failed', 'cleared',
                     'success', 'not_applicable']
Object = dict[str, Any]
Name = Annotated[str, ('pattern', r'\S')]
Positive = Annotated[int, ('minimum', 1)]
Rectangle = Annotated[list[int], ('minItems', 4), ('maxItems', 4)]
UidStatus = Literal['matched', 'mismatch', 'occluded', 'missing', 'wrong_page', 'unbound']
MaskedUid = Annotated[str, ('pattern', r'^[1-9][0-9]\*{4}[0-9]{2}$')]


class Failure(TypedDict):
    error: str
    error_code: str
    next: str
    device_owners: NotRequired[list[Object]]
    automatic_process_termination: NotRequired[Literal[False]]


ImageSize = Annotated[list[Positive], ('minItems', 2), ('maxItems', 2)]


class ImageInfo(TypedDict):
    """Optional MCP image metadata in original screen coordinates."""
    roi: Rectangle
    size: ImageSize
    source_size: ImageSize
    sha256: NotRequired[Annotated[str, ('pattern', '^[a-f0-9]{64}$')]]
    omitted: NotRequired[bool]
    omission_reason: NotRequired[Literal['identical', 'similar']]


class FormationEvidence(TypedDict, total=False):
    formation_index: int | None
    formation_count: int | None
    formation_own_count: int | None
    formation_support_occupied: bool
    formation_index_source: str
    formation_count_source: str
    formation_tab_scores: list[float]
    formation_occupied_slots: list[int]
    formation_empty_slots: list[int]
    formation_unknown_slots: list[int]


class PageFacts(FormationEvidence, total=False):
    state: Required[str]
    outcome: GameResult
    kills: int | None
    total: int
    leaks: int | None
    stars: int | None
    remaining_life: int | None
    auto_deploy_unlocked: bool | None
    stage_text: list[str]
    recognized_text: str
    story_available: bool
    sanity: int | None
    sanity_capacity: int | None
    sanity_source: str
    sanity_roi: Rectangle
    sanity_extended_roi: Rectangle
    ap_cost: int | None
    difficulty: str | None
    sandbox_mode: bool
    sandbox_assumptions_unselected: bool
    sandbox_assumptions: Object
    sandbox_settlement: bool
    sandbox_score: int | None
    sandbox_direct_map_return: bool
    policy_reminders: list[Object]
    currency_observations: Object
    currencies: Object


class Observation(PageFacts):
    observed_at: str
    screenshot: str | None
    words: NotRequired[list[Object]]
    matches: NotRequired[Object]
    image_info: NotRequired[ImageInfo]
    observation_detail: NotRequired[Literal['full', 'state', 'story', 'pixels']]


class UidVerification(TypedDict):
    account: Name
    status: UidStatus
    can_write: bool
    reason: Name
    page_states: list[str]
    observed_uid_masked: MaskedUid | None
    expected_uid_masked: MaskedUid | None
    frames_checked: Annotated[int, ('minimum', 0)]
    roi: Rectangle
    game_input: Literal[False]
    binding_source: NotRequired[Literal['roster', 'verified_isolation', 'none']]
    error_code: NotRequired[str]
    next: NotRequired[str]


class LastObservation(TypedDict):
    phase: Literal['before', 'after'] | None
    state: str
    observed_at: str | None
    screenshot: str | None
    screenshot_available: bool


class Handoff(TypedDict):
    context: Object
    parent_run_id: str | None
    executor: Executor | None
    game_result: GameResult
    last_observation: LastObservation
    evidence: dict[str, str]
    next: str
    requires_fresh_observation: Literal[True]
    warnings: list[str]


class Progress(TypedDict, total=False):
    status: str
    goal_status: str
    completed_runs: int


class DeepExplorationStatus(TypedDict):
    last_failed_stage: NotRequired[str]
    same_stage_failures: NotRequired[Positive]
    next: NotRequired[str]
    threshold: Positive
    consecutive_passes: Annotated[int, ('minimum', 0)]
    consecutive_attempts: NotRequired[Annotated[int, ('minimum', 0)]]
    max_skipped_rewards: Annotated[int, ('minimum', 0)]
    warning: Literal['deep_exploration_progress_unconfirmed'] | None


class InvestmentStatus(TypedDict):
    count: Annotated[int, ('minimum', 0)]
    total: Annotated[int, ('minimum', 0)]
    deposit: Annotated[int, ('minimum', 0), ('maximum', 999)] | None


class InvestmentProgress(TypedDict):
    warn_after: Positive
    stop_after: Positive
    consecutive_empty_runs: Annotated[int, ('minimum', 0)]
    last_run_invested: Annotated[int, ('minimum', 0)] | None
    warning: Literal['investment_no_progress'] | None


class TaskResult(TypedDict, total=False):
    investment: InvestmentStatus
    investment_progress: InvestmentProgress
    executor: Required[Executor]
    run_id: str
    context: Object
    error_code: str
    error: str
    game_result: GameResult
    goal_status: str
    progress: Progress
    settlements: list[Object]
    deep_exploration: DeepExplorationStatus
    next: str


class CoreExecution(TypedDict, total=False):
    """Worker receipt. A reused session reports log completeness only when it closes."""
    investment: InvestmentStatus
    investment_progress: InvestmentProgress
    executor: Required[Executor]
    evidence_dir: str
    core_version: str
    error: str
    error_code: str
    event_count: int
    events: list[Object]
    completion_events: list[Object]
    log_capture_complete: bool | None
    progress: Object
    session_directory: str
    stopped_after_current: bool
    stopped_after_battle: bool
    at_exploration_boundary: bool
    mode_completion: Object
    deep_exploration: DeepExplorationStatus
    roguelike_settlements: list[Object]
    settlement_images: list[Object]


class SettlementSummary(TypedDict):
    completed_runs: Annotated[int, ('minimum', 0)]
    last_settlement: Object | None
    requested_runs: NotRequired[int | None]


class Poll(TaskResult):
    evidence_dir: str
    handoff: Handoff
    current_observation: NotRequired[Observation]
    settlement_summary: NotRequired[SettlementSummary]
    process_alive: NotRequired[bool | None]
    stale: NotRequired[bool]


class DaemonSnapshot(TypedDict):
    active_phase: NotRequired[str]
    investment: NotRequired[InvestmentStatus]
    investment_progress: NotRequired[InvestmentProgress]
    goal_status: NotRequired[str]
    next: NotRequired[str]
    actionable_hint: NotRequired[str]
    run_id: str
    task: str
    state: Object
    executor: Executor | None
    process_alive: bool | None
    stale: NotRequired[bool]
    error: NotRequired[str]
    error_code: NotRequired[str]
    observed_state: NotRequired[str]
    progress: Progress | None
    settlements: SettlementSummary
    deep_exploration: NotRequired[DeepExplorationStatus]
    logs: Object
    evidence_dir: str
    stopped_after_battle: NotRequired[bool]
    battle_pause: NotRequired[Object | None]


class DaemonStatus(DaemonSnapshot):
    scheduler: Object
    wait_reason: NotRequired[Literal['process_exited', 'timeout', 'terminal_unverified']]


class StageSummary(TypedDict):
    file: str
    stage: Object
    tiles: Object
    route_count: int
    unavailable_route_count: int
    wave_count: int
    enemy_count: int
    enemies: list[Object]
    mechanics: Object
    truncated: bool


class SearchSummary(TypedDict):
    stage: NotRequired[str | None]
    keyword: NotRequired[str | None]
    page: NotRequired[int]
    cache_error: NotRequired[str | None]
    next: NotRequired[str]
    file: str | None
    candidates: list[Object]
    candidate_count: int
    rejected: list[Object]
    rejected_count: int
    truncated: bool


class MaterialBalance(TypedDict):
    name: str
    direct: int
    required: int
    available: int
    credited: int
    missing: int


class ResourceCost(TypedDict):
    required: int
    available: int
    credited: int
    missing: int
    minimum_required: int
    minimum_missing: int
    source: NotRequired[str]


class TrainingCosts(TypedDict):
    status: Literal['covered', 'shortage', 'incomplete', 'estimate']
    game_input: Literal[False]
    materials: dict[str, MaterialBalance]
    crafts: list[Object]
    experience: ResourceCost
    lmd: ResourceCost
    shortages: dict[str, int]
    unresolved: list[dict[str, str]]
    precision_limited: list[str]


class TrainingEstimate(TrainingCosts):
    account: str
    plan_count: Positive
    roster_at: NotRequired[str | None]
    depot_at: NotRequired[str | None]


class SpendingPreview(TypedDict):
    command: Literal['raise-operator', 'level-operator', 'daily']
    account: str
    changes: Annotated[list[Object], ('minItems', 1)]
    game_input: Literal[False]
    confirmation_required: bool
    confirmation_token: NotRequired[Annotated[str, ('pattern', '^[a-f0-9]{32}$')]]
    expires_in_seconds: NotRequired[Positive]
    estimate: NotRequired[Object]
    risks: NotRequired[list[Object]]
    batch: NotRequired[bool]
    from_current: NotRequired[bool]
    next: NotRequired[str]


class NativeTargets(TypedDict, total=False):
    role: str
    elite: Literal[1, 2]
    skill_level: Annotated[int, ('minimum', 2), ('maximum', 7)]
    skill_mastery: Annotated[list[Literal[0, 1, 2, 3]], ('minItems', 3), ('maxItems', 3)]


class Click(TypedDict):
    type: Literal['Click']
    rect: Rectangle


class Swipe(TypedDict):
    type: Literal['Swipe']
    begin: Rectangle
    end: Rectangle
    duration: NotRequired[Positive]


class Label(TypedDict):
    roi: Rectangle
    text: NotRequired[str | int]
    any_of: NotRequired[list[str | int]]


Labels = Annotated[list[Label], ('minItems', 1)]


class TrainingStep(TypedDict):
    kind: Literal['level', 'skill', 'module']
    target: int
    module: NotRequired[Name]
    before: Labels
    selected: Labels
    after: Labels
    action: Click | Swipe
    confirm: Click | Swipe


class TrainingPlan(TypedDict, total=False):
    operator: Required[Name]
    native: NativeTargets
    level: Annotated[int, ('minimum', 1), ('maximum', 90)] | Annotated[str, ('pattern', '^(max|0*[1-9]|0*[1-8][0-9]|0*90)$')]
    identity_roi: Rectangle
    steps: list[TrainingStep]


class BudgetPlan(TrainingPlan, total=False):
    modules: Annotated[dict[str, Literal[1, 2, 3]], ('minProperties', 1)]


class StageEntry(TypedDict, total=False):
    stage: Required[Name]
    type: Literal['battle', 'story']
    file: Name
    navigation: str | None
    event: str | None
    activity: str | None
    stage_id: str | None
    difficulty: Literal['standard', 'adverse']
    practice_first: bool
    zero_ap: bool | None
    formation: bool
    skip_story: bool
    reuse_practice_formation: bool
    borrow_missing: bool
    borrow_operator: Name | None
    account: Name | None
    sandbox: bool
    sandbox_lv1: Literal['auto', 'left', 'right']
    sandbox_lv2: Literal['auto', 'left', 'right']
    sandbox_skip_scored: bool
    allow_avoid: bool
    stall_timeout: Annotated[float, ('exclusiveMinimum', 0)] | None
    potion_max_expiry_days: Annotated[int, ('minimum', 1), ('maximum', 30)] | None
    save_auto_deploy: bool
    startup: bool
    timeout: Positive
    frame_interval: float


class NavigationStep(TypedDict, total=False):
    action: Required[Literal['home', 'clickword', 'click', 'swipe']]
    before: list[Object]
    expect_state: Name
    timeout: Annotated[float, ('minimum', 0)]
    text: Name
    values: list[int]


class NeededFacts(TypedDict):
    name: Name
    fields: Annotated[list[Name], ('minItems', 1)]


class PendingInspection(NeededFacts):
    id: Name


class InspectionBatch(TypedDict):
    account: Name
    status: Literal['preview', 'complete', 'incomplete']
    dry_run: bool
    pending: list[PendingInspection]
    deferred: list[Object]
    inspected: list[Object]
    incremental: bool
    max_age_days: Positive
    resumed_from: str | None
    run_id: NotRequired[str]
    executor: NotRequired[Executor]
    pending_count: NotRequired[int]
    inspected_count: NotRequired[int]
    deferred_count: NotRequired[int]
    truncated: NotRequired[bool]


class PracticeAttempt(TypedDict):
    file: Name
    executor: Executor
    game_result: GameResult
    evidence_dir: Name


class PracticeResult(TypedDict):
    attempts: Annotated[list[PracticeAttempt], ('maxItems', 3)]
    limit: NotRequired[Annotated[int, ('minimum', 1), ('maximum', 3)]]
    successful_file: NotRequired[Name]


class MatchCandidate(TypedDict):
    source_index: Annotated[int, ('minimum', 0)]
    file: Name
    operators: list[Name]
    replacements: list[Object]
    practice_blockers: list[str]
    band: NotRequired[Literal['ready', 'unchecked', 'borrow_candidate', 'train', 'missing']]
    map_checked: NotRequired[bool]
    checks: NotRequired[Object]
    account: NotRequired[Object]
    recommended_borrow: NotRequired[str | None]
    low_training_warnings: NotRequired[list[Object]]
    group_expansions: NotRequired[list[Object]]
    training_score: NotRequired[int]


class StrategyMatch(TypedDict):
    stage: Name
    account: Name
    difficulty: Literal['standard', 'adverse']
    report_file: Name
    status: Literal['matched', 'inspection_needed', 'no_match']
    inspection_needed: list[NeededFacts]
    candidates: Annotated[list[MatchCandidate], ('maxItems', 5)]
    avoid_operators: NotRequired[list[Name]]
    borrow_recommendations: NotRequired[list[Object]]
    source_count: NotRequired[int]
    rejected_count: NotRequired[int]
    truncated: NotRequired[bool]
    run_id: NotRequired[str]
    executor: NotRequired[Executor]
    game_result: NotRequired[GameResult]
    practice: NotRequired[PracticeResult]
