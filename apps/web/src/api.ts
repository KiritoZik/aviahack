export interface Scenario {
  id: string;
  label: string;
  origin_class: "synthetic" | "historically_anchored";
  reference_cutoffs: string[];
}

export async function listScenarios(signal: AbortSignal): Promise<Scenario[]> {
  const response = await fetch("/api/v1/scenarios", { signal });
  if (!response.ok) {
    throw new Error(`Scenario catalog returned HTTP ${response.status}`);
  }
  return response.json();
}
