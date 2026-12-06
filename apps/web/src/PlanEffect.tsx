import type { Plan } from "./carrier-api";
import { rub, tonnes } from "./presentation";

function costs(plan: Plan) {
  return {
    strategy: plan.strategy,
    delivered_kg: plan.delivered_kg,
    direct_cost_rub: plan.direct_cost_rub,
    shortfall_cost_rub: plan.shortfall_cost_rub ?? null,
    total_cost_rub: plan.total_cost_rub,
  };
}

// Both plans must belong to the same calculation, including the same event.
export function compareCosts(baseline: Plan, chosen: Plan) {
  return {
    baseline: costs(baseline),
    chosen: costs(chosen),
    added_trips: chosen.moves.filter(move => !baseline.moves.some(old => old.path_id === move.path_id))
      .map(({ path_id, label, kg }) => ({ path_id, label, kg })),
    direct_change_rub: chosen.direct_cost_rub - baseline.direct_cost_rub,
    avoided_shortfall_rub: baseline.shortfall_cost_rub == null || chosen.shortfall_cost_rub == null
      ? null : baseline.shortfall_cost_rub - chosen.shortfall_cost_rub,
    modeled_effect_rub: baseline.total_cost_rub - chosen.total_cost_rub,
  };
}

export function PlanEffect({ baseline, chosen }: { baseline: Plan; chosen: Plan }) {
  const { direct_change_rub: direct, avoided_shortfall_rub: avoided, modeled_effect_rub: effect, added_trips: added } = compareCosts(baseline, chosen);
  return <section className="plan-effect" aria-label="Эффект перепланирования">
    <h3>Эффект перепланирования на одном срезе · {rub(effect)}</h3>
    <p>К сроку · {tonnes(baseline.delivered_kg)} → {tonnes(chosen.delivered_kg)}.
      {added.map(move => <span key={move.path_id}> Добавлен рейс «{move.label}» · {tonnes(move.kg)}.</span>)}</p>
    <p>Прямые затраты · {rub(baseline.direct_cost_rub)} → {rub(chosen.direct_cost_rub)}
      {direct !== 0 && <> ({direct > 0 ? "+" : "−"}{rub(Math.abs(direct))})</>}.</p>
    {baseline.shortfall_cost_rub != null && chosen.shortfall_cost_rub != null &&
      <p>Модельные последствия остатка · {rub(baseline.shortfall_cost_rub)} → {rub(chosen.shortfall_cost_rub)}.</p>}
    {avoided != null && (avoided !== 0 || direct !== 0) && <p>
      Снижение последствий за вычетом изменения прямых затрат<br/>
      <strong>{rub(avoided)} {direct >= 0 ? "−" : "+"} {rub(Math.abs(direct))} = {rub(effect)}</strong>
    </p>}
    <p>Полная модельная стоимость · {rub(baseline.total_cost_rub)} → {rub(chosen.total_cost_rub)}. Оплата учитывается отдельно по документам в истории.</p>
  </section>;
}
