import { useEffect, useState } from "react";
import type { Action, Option, Snapshot } from "./contracts";
import { carrierPlanLabels, carrierRequest, getStoredReplay, readCarrierToken, type CarrierLink, type Plan, type PlanKind, type Preview } from "./carrier-api";
import { seasonalEpisode } from "./SeasonalEvidence";
import { tripLabel } from "./dispatch-presentation";
import { optionStatus, rub, tonnes } from "./presentation";
import { dispatchDepthMargin } from "./DispatchDepth";

export type MapPanel = "summary" | "risks" | "routes" | "metrics";
export interface MapView {
  panel?: MapPanel;
  path?: string;
  policy?: PlanKind;
}

export function readMapView(url: URLSearchParams): MapView {
  const panel = url.get("panel");
  const policy = url.get("policy");
  return {
    panel: panel === "summary" || panel === "risks" || panel === "routes" || panel === "metrics" ? panel : undefined,
    path: url.get("voyage") || undefined,
    policy: policy && Object.hasOwn(carrierPlanLabels, policy) ? policy as PlanKind : undefined,
  };
}

export function season(at: string) {
  return ["Зима", "Весна", "Лето", "Осень"][Math.floor(((new Date(at).getUTCMonth() + 1) % 12) / 3)];
}

export interface Voyage {
  id: string;
  label: string;
  kind: string;
  title: string;
  deadlineKg: number | null;
  remainingKg: number | null;
  cost: number | null;
  arrival: string | null;
  latest: string | null;
  actions: Action[];
  status: string;
  reasons: string[];
  option?: Option;
  plan?: Plan;
}

function riverVoyage(snapshot: Snapshot, option: Option): Voyage {
  const risk = snapshot.risk!;
  const baseline = risk.baseline.id === option.id;
  const feasible = option.status === "feasible";
  const strategy = risk.strategies.find(item => item.path_id === option.id);
  const margin = dispatchDepthMargin(snapshot, option);
  const withOption = feasible && risk.expected_kg != null ? risk.expected_kg + option.kg : null;
  const deadlineKg = baseline ? risk.expected_kg : strategy?.deadline_kg ?? withOption;
  const primary = snapshot.lot_states?.find(lot => lot.lot_id === risk.lot);
  const remainingKg = primary && feasible ? Math.max(0, primary.remaining_kg - risk.baseline.kg - option.kg) : null;
  const keepsBaseline = risk.baseline.status === "feasible" && risk.baseline.kg > 0;
  const status = !feasible && margin != null && margin < 0 ? "Недостаточная глубина" : optionStatus[option.status];
  return {
    id: option.id, label: tripLabel(option), actions: option.actions, option,
    title: baseline ? "Без корректировок" : tripLabel(option),
    kind: baseline ? "Исходный план" : "Вариант рейса",
    deadlineKg, remainingKg: baseline ? risk.shortfall_kg : strategy?.remaining_kg ?? remainingKg,
    cost: strategy?.total_cost_rub ?? (feasible ? option.cost_rub + (!baseline && keepsBaseline ? risk.baseline.cost_rub : 0) : null),
    arrival: strategy?.final_at ?? (feasible ? [option.acceptance_at, ...(keepsBaseline ? [risk.baseline.acceptance_at] : [])].sort().at(-1)! : null),
    latest: option.latest_start, status, reasons: option.reasons,
  };
}

export function riverChoices(snapshot: Snapshot) {
  const risk = snapshot.risk;
  if (!risk) return [];
  const options = risk.options.map(option => riverVoyage(snapshot, option));
  options.sort((a,b) => (a.cost ?? Infinity) - (b.cost ?? Infinity));
  return [riverVoyage(snapshot, risk.baseline), ...options];
}

export function planVoyage(plan: Plan): Voyage {
  const moves = [...plan.moves, ...(plan.retained_moves ?? [])];
  const actions = moves.flatMap(move => move.actions ?? []);
  return {
    id: plan.strategy, title: carrierPlanLabels[plan.strategy], kind: plan.strategy === "baseline" ? "Исходный план" : "Общий расчёт",
    label: moves.map(move => move.label).join(", ") || carrierPlanLabels[plan.strategy],
    cost: plan.direct_cost_rub, deadlineKg: plan.delivered_kg, remainingKg: plan.remaining_kg,
    latest: plan.latest_start, arrival: plan.acceptance_at ?? null, actions, plan,
    status: moves.length ? "По расчёту" : "Назначений нет",
    reasons: [...new Set(plan.rows.flatMap(row => row.reasons))],
  };
}

export const voyageDetail = (voyage: Voyage) => [
  voyage.deadlineKg != null && tonnes(voyage.deadlineKg) + " к сроку",
  voyage.remainingKg != null && "остаток " + tonnes(voyage.remainingKg),
  voyage.cost != null && rub(voyage.cost),
].filter(Boolean).join(" · ");

type CalculationView = { key: string; preview?: Preview; saved?: Plan; error?: string };

export function useMapCalculation(snapshot: Snapshot, link?: CarrierLink) {
  const [result, setResult] = useState<CalculationView>();
  const [retry, setRetry] = useState(0);
  const episode = seasonalEpisode(snapshot.scenario_id);
  const token = link ? readCarrierToken() : undefined;
  const key = [snapshot.snapshot_id, link?.snapshotId, link?.runId, link?.decisionId, link?.live, !!token, snapshot.as_of, retry].join("/");
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    async function load(): Promise<CalculationView> {
      if (link && token) {
        const { run, decision } = await getStoredReplay(link, token, signal);
        if (run.snapshot_id !== link.snapshotId || (decision && decision.scenario_id && decision.scenario_id !== snapshot.scenario_id))
          throw new Error("Сохранённое решение относится к другой поставке.");
        const plannedAt = Date.parse(run.preview.as_of);
        const cutoff = Date.parse(snapshot.as_of);
        if (!link.live && plannedAt !== cutoff) throw new Error("Срез сохранённого расчёта отличается от выбранной даты.");
        if (plannedAt === cutoff) {
          return { key, preview: run.preview, saved: decision?.plan };
        }
        const saved = plannedAt < cutoff ? decision?.plan : undefined;
        if (!episode) return { key, saved };
        const query = new URLSearchParams({ scenario_id: snapshot.scenario_id, as_of: snapshot.as_of });
        return { key, saved, preview: await carrierRequest<Preview>("/seasonal-preview?" + query, undefined, undefined, signal) };
      }
      if (episode && (!link || link.live)) {
        const query = new URLSearchParams({ scenario_id: snapshot.scenario_id, as_of: snapshot.as_of });
        return { key, preview: await carrierRequest<Preview>("/seasonal-preview?" + query, undefined, undefined, signal) };
      }
      return { key };
    }
    load().then(value => {
      if (!signal.aborted) setResult(value);
    }).catch(error => {
      if (!signal.aborted) setResult({ key, error: error instanceof Error ? error.message : "Расчёт недоступен." });
    });
    return () => controller.abort();
  }, [key, token, episode, link, snapshot.as_of, snapshot.scenario_id]);
  const active = result?.key === key ? result : undefined;
  const evidenceAccess = link && !link.live ? { snapshotId: link.snapshotId, token } : {};
  return { episode, evidenceAccess, calculation: active?.preview?.after, saved: active?.saved, error: active?.error,
    pending: !active && !!(episode || link), retry: () => setRetry(value => value + 1) };
}
