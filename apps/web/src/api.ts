import type { Evaluation, Scenario, Snapshot, StationLevelForecast } from "./contracts";

export const demoId = "demo-indigirka-coal-v1";

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

const endpoint = (id: string, resource: string, query: string) => `/api/v1/scenarios/${encodeURIComponent(id)}/${resource}?${query}`;

export function listScenarios(signal: AbortSignal) {
  return get<Scenario[]>("/api/v1/scenarios", signal);
}

export function fetchSnapshot(id: string, query: string, signal: AbortSignal) {
  return get<Snapshot>(endpoint(id, "snapshot", query), signal);
}

export function fetchEvaluation(id: string, query: string, signal: AbortSignal, revision?: string) {
  const filters = new URLSearchParams(query);
  if (revision) filters.set("revision", revision);
  return get<Evaluation>(endpoint(id, "evaluation", filters.toString()), signal);
}

export function fetchStationLevelForecast(snapshot: Snapshot, signal: AbortSignal) {
  const filters = new URLSearchParams({ as_of: snapshot.as_of, point: snapshot.point });
  if (snapshot.revision) filters.set("revision", snapshot.revision);
  return get<StationLevelForecast>(endpoint(snapshot.scenario_id, "station-forecast", filters.toString()), signal);
}
