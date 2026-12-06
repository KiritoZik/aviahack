// Fields mirror the FastAPI response schemas.
export interface Action {
  segment: string;
  origin: string;
  destination: string;
  mode: "river" | "sea" | "road" | "air";
  operation: string;
  resources: Array<string>;
  start: string;
  end: string;
}

export interface ForecastDay {
  day: string;
  estimate_cm: number;
  cautious_cm: number | null;
  historical_mae_cm: number | null;
  persistence_mae_cm: number | null;
  n: number;
  change_from_observation_cm?: number;
}

export interface Evidence {
  kind: "observation" | "forecast" | "historical_outcome";
  segment: string;
  measure: string;
  unit: string;
  value: string;
  issued_at: string;
  known_at: string;
  period: Period;
  source_ref: string;
  quality: string;
  daily?: ForecastDay[] | null;
  observed_at?: string;
}

export interface StationLevelForecast {
  point: string;
  as_of: string;
  revision: string;
  river: string | null;
  gauge: string | null;
  availability_basis: string | null;
  latest: { day: string; known_at: string; source_ref: string; level_cm: number } | null;
  observation_count: number;
  forecast: Evidence | null;
  missing_reason: "no_station_data" | "no_known_observations" | "stale_observations" | null;
}

export interface Option {
  id: string;
  label: string;
  status: "feasible" | "conditional" | "excluded";
  kg: number;
  volume_m3: number;
  remaining_request_kg: number;
  cost_rub: number;
  acceptance_at: string;
  latest_start: string;
  exposure: number;
  reasons: Array<string>;
  actions: Array<Action>;
}

export interface Period {
  start: string;
  end: string;
}

export interface Receipt {
  node: string;
  act_id: string;
  lot: string;
  point: string;
  cargo: string;
  kind: "transfer" | "final";
  kg: number;
  occurred_at: string;
  known_at: string;
  source_ref?: string | null;
}

export interface LotState {
  lot_id: string;
  point: string;
  cargo: string;
  obligation_kg: number;
  accepted_kg: number;
  remaining_kg: number;
  locations_kg: Record<string, number>;
}

export interface Risk {
  shipment_id: string;
  lot: string;
  priority: number;
  deadline: string;
  segment: string;
  expected_kg: number | null;
  shortfall_kg: number | null;
  latest_start: string | null;
  slack_h: number | null;
  timing_basis?: "expired_schedule";
  status: "proposal" | "conditional" | "no_solution" | "fulfilled";
  basis: string;
  source_refs: Array<string>;
  missing: Array<string>;
  baseline: Option;
  options: Array<Option>;
  strategies: Array<Strategy>;
}

export interface Strategy {
  strategy: "deliverability" | "cost" | "time";
  path_id: string;
  deadline_kg: number;
  remaining_kg: number;
  total_cost_rub: number;
  final_at: string;
}

export interface Totals {
  plan_version: string | null;
  season_kg: number | null;
  due_kg: number | null;
  accepted_kg: number | null;
  gap_kg: number | null;
  remaining_kg: number | null;
  completeness: "complete" | "unknown";
  missing_reason: string | null;
}

export interface PublishedFact {
  scope: string;
  measure: string;
  value_t: number;
  as_at: string;
  known_at: string;
  source_ref: string;
  quality: string;
}

export interface AllocationLoad {
  loaded_kg: number;
  loaded_m3: number;
  remaining_kg: number;
}

export interface AllocationRow {
  shipment_id: string;
  lot: string;
  cargo: string;
  cargo_label: string;
  priority: number;
  requested_kg: number;
  baseline_kg: number;
  adjusted_kg: number;
  remaining_kg: number;
  reasons: string[];
}

export interface Allocation {
  resource_id: string;
  capacity_kg: number;
  capacity_m3: number;
  period: Period;
  source_ref: string;
  protected_bookings: (Period & { shipment_id: string })[];
  baseline: AllocationLoad;
  adjusted: AllocationLoad;
  rows: AllocationRow[];
}

export interface HydroCheck {
  segment: string;
  target_date: string;
  path_id: string;
  path_label: string;
  forecast_issued_at: string;
  forecast_source_ref: string;
  forecast_depth_cm: number;
  cautious_depth_cm: number | null;
  actual_depth_cm: number | null;
  actual_available_at: string | null;
  actual_source_ref: string | null;
  required_depth_cm: number | null;
  forecast_passable: boolean | null;
  actual_passable: boolean | null;
  same_condition: boolean | null;
  historical_mae_cm: number | null;
  persistence_mae_cm: number | null;
  n: number;
}

export interface HydroValidationRow {
  segment: string;
  target_date: string;
  horizon_days: number;
  forecast_issued_at: string;
  forecast_source_ref: string;
  forecast_depth_cm: number;
  cautious_depth_cm: number | null;
  actual_depth_cm: number | null;
  actual_available_at: string | null;
  actual_source_ref: string | null;
  absolute_error_cm: number | null;
  historical_mae_cm: number | null;
  persistence_mae_cm: number | null;
  n: number;
}

export interface PassageDepthEstimate extends Period {
  segment: string;
  path_id: string;
  path_label: string;
  first_date: string;
  last_date: string;
  required_depth_cm: number | null;
  probability: number | null;
  matching_cases: number | null;
  calibration_cases: number;
}

export interface ScheduledVoyage {
  lot: string;
  path_id: string;
  label: string;
  deadline: string;
  baseline: boolean;
  actions: Array<Action & { carriers: string[]; draft_cm: number | null }>;
}

export interface Snapshot {
  scheduled_voyages?: ScheduledVoyage[];
  contingency?: import("./Contingency").ContingencyAnalysis | null;
  revision?: string;
  allocation?: Allocation | null;
  scenario_id: string;
  snapshot_id: string;
  as_of: string;
  point: string;
  cargo: string;
  points: Record<string, string>;
  cargos: Record<string, string>;
  origin_class: "synthetic";
  totals: Totals;
  lot_states?: LotState[];
  receipts: Array<Receipt>;
  evidence: Array<Evidence>;
  published_facts?: PublishedFact[];
  depth_windows?: PassageDepthEstimate[];
  risk: Risk | null;
}

export interface StationIceCheck {
  forecast: {
    issue_id: string; river: string; station: string; phenomenon: string; window_label: string;
    validity: { start: string; end: string }; known_at: string; availability_basis: string; source_ref: string;
  };
  report: {
    report_date: string; occurred_at: string | null; published_at: string; statement: string;
    source_ref: string; rss_ref: string;
  } | null;
  reported_inside_window: boolean | null;
}

export interface Evaluation {
  ice_checks?: StationIceCheck[];
  hydro_checks?: HydroCheck[];
  hydro_validation?: HydroValidationRow[];
  snapshot_id: string;
  outcome_revision?: string | null;
  evidence_known: Array<Evidence>;
  observed?: Array<Evidence>;
  later: Array<Evidence>;
  published_facts?: PublishedFact[];
  later_published_facts?: PublishedFact[];
  baseline_kg: number | null;
  alternatives: Array<Strategy>;
  comparison_basis: string;
}

export interface Scenario {
  default_point?: string;
  default_cargo?: string;
  id: string;
  label: string;
  origin_class: "synthetic" | "historically_anchored";
  reference_cutoffs: Array<string>;
}
