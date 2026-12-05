import type { Option, Risk, Strategy } from "./contracts";

export const yanaId = "yana-food-v2";
export const scenarioContext: Record<string, { basin: string; point: string; cargo: string; pointLabel: string; cargoLabel: string }> = {
  [yanaId]: { basin: "Яна", point: "ust-kuyga", cargo: "food", pointLabel: "Усть-Куйга", cargoLabel: "Продовольствие" },
  "demo-indigirka-coal-v1": { basin: "Индигирка", point: "belaya-gora", cargo: "coal", pointLabel: "Белая Гора", cargoLabel: "Уголь" },
};

const nodes: Record<string, string> = {
  "belaya-gora": "Белая Гора", chokurdakh: "Чокурдах", "demo-transfer": "Учебный причал",
  "ust-kuyga": "Усть-Куйга", "ust-kuiga": "Усть-Куйга", kazachye: "Казачье", severny: "Северный",
};
export const nodeLabel = (node: string, points: Record<string, string> = {}) => points[node] ?? nodes[node] ?? node;
export const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
export const tonnes = (kg: number | null) => kg == null ? "—" : `${number.format(kg / 1000)} т`;
export const rub = (value: number) => `${number.format(value)} ₽`;
export const date = (value: string) => new Date(value).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
export const shortDate = (value: string) => new Date(value).toLocaleDateString("ru-RU", { day: "numeric", month: "short", timeZone: "UTC" }).replace(/\.$/, "");
export function time(value: string) {
  const instant = new Date(value);
  return instant.toLocaleTimeString("ru-RU", {
    hour: "2-digit", minute: "2-digit", second: instant.getUTCSeconds() ? "2-digit" : undefined, timeZone: "UTC",
  });
}
export const stamp = (value: string | null) => value ? `${shortDate(value)}, ${time(value)} UTC` : "—";

export const strategyLabel: Record<Strategy["strategy"], string> = {
  deliverability: "Максимум к сроку", cost: "Меньше затрат", time: "Быстрее",
};
export const riskStatus: Record<Risk["status"], string> = {
  proposal: "Есть корректировка", conditional: "Нужно подтверждение", no_solution: "Нет допустимого варианта", fulfilled: "Обязательство покрыто",
};
export const optionStatus: Record<Option["status"], string> = {
  feasible: "Допустим по сценарию", conditional: "Нужно подтверждение", excluded: "Исключён",
};
export const modeLabel = { river: "Река", sea: "Море", air: "Авиация", road: "Автодорога" };
export const evidenceLabel = { observation: "Наблюдение", forecast: "Прогноз", historical_outcome: "Архивная публикация" };
