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

export interface Snapshot {
  scenario_id: string;
  snapshot_id: string;
  as_of: string;
  point: string;
  cargo: string;
  points: Record<string, string>;
  cargos: Record<string, string>;
  origin_class: "synthetic";
  totals: Totals;
  receipts: Array<Receipt>;
  evidence: Array<Evidence>;
  published_facts?: PublishedFact[];
  risk: Risk | null;
}

export interface Evaluation {
  snapshot_id: string;
  evidence_known: Array<Evidence>;
  observed?: Array<Evidence>;
  later: Array<Evidence>;
  baseline_kg: number | null;
  alternatives: Array<Strategy>;
  comparison_basis: string;
}

export interface Scenario {
  id: string;
  label: string;
  origin_class: "synthetic" | "historically_anchored";
  reference_cutoffs: Array<string>;
}
