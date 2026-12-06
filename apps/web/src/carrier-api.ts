import type { Action } from "./contracts";

export const carrierPlanLabels = {
  critical: "Критические обязательства",
  direct_cost: "Минимум прямых затрат",
  total_cost: "Минимум полной стоимости",
  baseline: "Исходный план",
};
export type PlanKind = keyof typeof carrierPlanLabels;

export interface ObservationInput {
  observed_at: string;
  published_at: string;
  known_at: string;
  source_ref: string;
  depth_cm: number;
}

export interface ManualSoundingInput extends ObservationInput {
  schema_version: 2;
  segment: string;
  validity: { start: string; end: string };
}

export interface SoundingReach {
  segment: string;
  start: string;
  end: string;
  trips: string[];
}

export interface CarrierEvent extends ObservationInput {
  id: string;
  segment: string;
  schema_version?: 2;
  validity?: ManualSoundingInput["validity"];
  origin_class: "synthetic";
  availability_basis: "replay_clock";
  received_at: string | null;
}

export interface Lot {
  lot: string;
  cargo_label: string;
  priority: number;
  requested_kg: number;
  delivered_kg: number;
  remaining_kg: number;
  reasons: string[];
}

export interface CarrierLimit {
  leg_start?: string;
  leg_end?: string;
  segment: string;
  start: string;
  end: string;
  limit_kind: "depth" | "ice" | "wind" | "transfer" | "road" | "resource" | "air";
  depth_cm: number | null;
  required_depth_cm: number | null;
  margin_cm: number | null;
  spare_cm?: number | null;
  known_at: string | null;
  source_ref: string | null;
  status: "observed" | "scenario" | "forecast" | "unknown";
  max_kg: number | null;
  gross_limit_kg?: number | null;
  empty_mass_kg?: number | null;
  reason: string;
}

export interface Move {
  booked_kg?: number;
  reconciliation_notes?: string[];
  path_id: string;
  label: string;
  resource_id: string;
  kg: number;
  volume_m3?: number;
  draft_cm: number | null;
  latest_start: string;
  acceptance_at: string;
  assignments: { lot: string; kg: number }[];
  actions?: Action[];
  leg_limits?: CarrierLimit[];
  reservations?: { resource_id: string; start: string; end: string }[];
}

export interface Plan {
  strategy: PlanKind;
  rows: Lot[];
  moves: Move[];
  delivered_kg: number;
  critical_shortfall_kg: number;
  remaining_kg: number;
  direct_cost_rub: number;
  total_cost_rub: number;
  latest_start: string | null;
  acceptance_at?: string | null;
  shortfall_cost_rub?: number;
  scenario_costs?: {
    scenario_id: string; weather_release_id: string | null; weight: number;
    delivered_kg: number; shortfall_cost_rub: number; calibration_status: string; unconfirmed_kg?: number;
  }[];
  retained_moves?: Move[];
}

export interface Calculation {
  as_of: string;
  status: "proposal" | "partial" | "conditional" | "closed" | "fulfilled";
  baseline: Plan;
  plans: Plan[];
  trips: {
    status?: "feasible" | "conditional" | "excluded" | "standby";
    path_id: string; label: string; max_kg: number | null; depth_cm: number | null; source_ref?: string; event_source_ref: string | null; reasons: string[];
    event_id?: string | null;
    limiting_depth_index?: number;
    reference_sounding?: { event_id: string; depth_cm: number; source_ref: string; known_at: string };
    leg_limits?: CarrierLimit[];
  }[];
  same_volume_plans?: Plan[];
  comparison_volume_kg?: number | null;
  search?: { enumerated: number; loading_unit_kg: number; candidate_paths: string[] } | null;
  effects?: { strategy: PlanKind; modeled_effect_rub: number; confirmed_cost_rub: number | null }[];
}

export interface Preview {
  as_of: string;
  event: CarrierEvent | null;
  before: Calculation;
  after: Calculation;
}

export interface PlanningRun {
  id: string;
  snapshot_id: string;
  preview: Preview;
}

export interface Demo {
  label: string;
  as_of: string;
  observation: ObservationInput;
  preview: Preview;
}

export interface Decision {
  id: string;
  planning_run_id: string;
  snapshot_id: string;
  scenario_id?: string;
  as_of: string;
  decided_at: string;
  strategy: PlanKind;
  reason: string;
  plan: Plan;
}

export interface Acceptance {
  id: string;
  lot_id: string;
  accepted_kg: number;
  kind?: "final" | "transfer" | "arrival";
  node?: string | null;
  occurred_at: string;
  known_at: string;
  source_ref: string;
}

export interface ConfirmedCosts {
  decision_id: string;
  outcome_revision: string;
  confirmed_cost_rub: number | null;
  documents: {
    document_id: string;
    source_ref: string;
    amount_rub: number;
    paid_at: string;
    known_at: string;
  }[];
}

export interface CarrierLink {
  snapshotId: string;
  runId?: string;
  decisionId?: string;
  previousDecision?: DecisionReference;
  live?: boolean;
}

export interface DecisionReference {
  snapshotId: string;
  runId: string;
  decisionId: string;
}

export function readCarrierLink(query: URLSearchParams): CarrierLink | undefined {
  const snapshotId = query.get("snapshot_id");
  const runId = query.get("run_id") ?? undefined;
  if (!snapshotId) return undefined;
  const previousSnapshotId = query.get("previous_snapshot_id");
  const previousRunId = query.get("previous_run_id");
  const previousDecisionId = query.get("previous_decision_id");
  const previousDecision = previousSnapshotId && previousRunId && previousDecisionId
    ? { snapshotId: previousSnapshotId, runId: previousRunId, decisionId: previousDecisionId } : undefined;
  return { snapshotId, runId, decisionId: query.get("decision_id") || undefined, previousDecision, live: query.get("live") === "1" };
}

export function decisionUrl(decision: DecisionReference, scenario: string, asOf: string, point: string, cargo: string, lot?: string) {
  const params = new URLSearchParams({
    section: "carrier", scenario, as_of: asOf, point, cargo, snapshot_id: decision.snapshotId,
    run_id: decision.runId, decision_id: decision.decisionId, live: "1",
  });
  if (lot) params.set("lot", lot);
  return `?${params}`;
}

export interface PlanningJob {
  id: string;
  snapshot_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  error: string | null;
}

export type WorkingResult = { preview: Preview };

const endpoint = "/api/v1/carrier";
const errorMessages: Record<number, string> = {
  401: "Проверьте ключ локального пилота.",
  403: "Для этой операции нужен ключ локального пилота.",
  404: "Расчёт или запись не найдены.",
  409: "Данные изменились или запись уже существует. Проверьте текущий расчёт.",
  422: "Сервер отклонил введённые данные. Проверьте даты, источник и значения.",
  503: "Сервис перепланирования недоступен. Повторите попытку.",
};
const carrierErrors: Record<string, string> = {
  carrier_arrival_requires_final_leg: "Укажите конечный рейс и фактическое время прибытия.",
  carrier_arrival_exceeds_assignment: "Масса прибытия превышает загрузку этой партии на рейсе.",
  carrier_acceptance_exceeds_lot: "Масса приёмки превышает остаток партии или массу назначения.",
  carrier_acceptance_precedes_decision: "Приёмка указана раньше среза решения.",
  carrier_acceptance_precedes_shipment: "К этому времени прибытие к получателю ещё не подтверждено. Укажите время после планового прибытия или приложите подтверждение досрочного прибытия.",
  carrier_document_already_imported: "Этот документ по партии уже есть в импортированных актах.",
  carrier_event_conflict: "Промер с тем же участком, источником и временем уже зарегистрирован с другими данными.",
  carrier_event_wrong_corridor: "Участок промера отсутствует в доступных маршрутах на выбранную дату.",
  carrier_execution_conflict: "Акт с таким документом уже зарегистрирован с другими данными.",
  carrier_manifest_already_assigned: "По этим партиям уже есть начатые или подтверждённые операции. Пересчитайте срез.",
  carrier_no_manifest_for_selection: "На этот срез нет манифеста общего рейса для выбранного получателя и груза.",
  carrier_resource_event_conflict: "Документ об отказе уже записан для этого ресурса с другим интервалом или временем доступности.",
  carrier_resource_already_reserved: "Ресурс уже забронирован на этот интервал. Пересчитайте по актуальным броням.",
  carrier_scenario_unavailable: "На этот срез данные сценария ещё недоступны.",
  carrier_snapshot_stale: "Снимок устарел. Запустите расчёт по доступным данным.",
  carrier_strategy_unavailable: "Для выбранной политики нет рейса, доступного к бронированию.",
  carrier_wrong_recipient: "Приёмку может подтвердить конечный получатель партии.",
};

export class CarrierRequestError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

export async function carrierRequest<T>(path: string, token?: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${endpoint}${path}`, {
    method: body ? "POST" : "GET",
    headers: {
      ...(token && { Authorization: `Bearer ${token}` }),
      ...(body && { "Content-Type": "application/json" }),
    },
    body: body && JSON.stringify(body),
    cache: "no-store",
    signal,
  }).catch(error => {
    if (signal?.aborted) throw error;
    throw new Error("Не удалось соединиться с сервисом перепланирования.");
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => undefined);
    const detail = payload?.detail;
    const localized = typeof detail === "string"
      ? carrierErrors[detail] ?? (/[А-Яа-яЁё]/.test(detail) ? detail : undefined)
      : undefined;
    throw new CarrierRequestError(response.status, localized ?? errorMessages[response.status] ?? "Не удалось выполнить запрос. Повторите попытку.");
  }
  return response.json();
}


const tokenKey = "arcticflow:carrier-pilot-key";

export function readCarrierToken() {
  try {
    return sessionStorage.getItem(tokenKey) ?? "";
  } catch {
    return "";
  }
}

export function saveCarrierToken(value: string) {
  try {
    if (value) sessionStorage.setItem(tokenKey, value);
    else sessionStorage.removeItem(tokenKey);
  } catch {
    // The form still holds the key while this view is open.
  }
}

export function getStoredReplay(link: CarrierLink, token: string, signal: AbortSignal) {
  const params = new URLSearchParams();
  if (link.runId) params.set("run_id", link.runId);
  if (link.decisionId) params.set("decision_id", link.decisionId);
  const path = `/snapshots/${encodeURIComponent(link.snapshotId)}/planning-run`;
  return carrierRequest<{ run: PlanningRun; decision: Decision | null }>(`${path}?${params}`, token, undefined, signal);
}
