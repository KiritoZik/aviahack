import type { Snapshot } from "./contracts";
import { SourceLink } from "./Forecast";
import { number, stamp, tonnes } from "./presentation";

const priorities: Record<number, string> = { 1: "I", 2: "II", 3: "III" };

export function AllocationComparison({ allocation, cargos }: { allocation: NonNullable<Snapshot["allocation"]>; cargos: Snapshot["cargos"] }) {
  const { baseline, adjusted, capacity_kg, capacity_m3, period, protected_bookings, resource_id, rows, source_ref } = allocation;
  return <section className="allocation-comparison" aria-labelledby="allocation-title">
    <div className="analysis-section-heading">
      <div><h3 id="allocation-title">Распределение мест по приоритету</h3><p>Вместимость {tonnes(capacity_kg)} · {number.format(capacity_m3)} м³</p></div>
      <span className="badge neutral">Учебная логистика</span>
    </div>
    <div className="allocation-summary">
      <div><h4>По плану · модель</h4><p><strong>{tonnes(baseline.loaded_kg)}</strong> · {number.format(baseline.loaded_m3)} м³</p><p>Остаток {tonnes(baseline.remaining_kg)}</p></div>
      <div><h4>По приоритету · модель</h4><p><strong>{tonnes(adjusted.loaded_kg)}</strong> · {number.format(adjusted.loaded_m3)} м³</p><p>Остаток {tonnes(adjusted.remaining_kg)}</p></div>
    </div>
    <ol className="allocation-rows" aria-label="Результат по партиям">
      {[...rows].sort((a, b) => a.priority - b.priority).map(row => <li key={`${row.shipment_id}-${row.lot}`}>
        <div className="allocation-row-label"><span className="badge neutral">Приоритет {priorities[row.priority] ?? row.priority}</span><strong>{row.cargo_label || cargos[row.cargo] || row.cargo}</strong></div>
        <dl>
          <div><dt>Запрос</dt><dd>{tonnes(row.requested_kg)}</dd></div>
          <div><dt>По плану</dt><dd>{tonnes(row.baseline_kg)}</dd></div>
          <div><dt>По приоритету</dt><dd>{tonnes(row.adjusted_kg)}</dd></div>
          <div><dt>Остаток</dt><dd className={row.remaining_kg > 0 ? "allocation-remainder" : undefined}>{tonnes(row.remaining_kg)}</dd></div>
        </dl>
        {row.remaining_kg > 0 && row.reasons.length > 0 && <ul className="allocation-reasons">{row.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}
      </li>)}
    </ol>
    <details className="detail allocation-resources"><summary>Ресурс, брони и источник расчёта</summary>
      <dl className="short-data">
        <div><dt>Ресурс</dt><dd>{resource_id}</dd></div>
        <div><dt>Окно перевозки</dt><dd><time dateTime={period.start}>{stamp(period.start)}</time> — <time dateTime={period.end}>{stamp(period.end)}</time></dd></div>
        {protected_bookings.map(booking => <div key={`${booking.shipment_id}-${booking.start}`}><dt>Защищённая бронь · {booking.shipment_id}</dt><dd><time dateTime={booking.start}>{stamp(booking.start)}</time> — <time dateTime={booking.end}>{stamp(booking.end)}</time></dd></div>)}
      </dl>
      <p><SourceLink source={source_ref} label="Источник параметров расчёта"/></p>
    </details>
  </section>;
}
