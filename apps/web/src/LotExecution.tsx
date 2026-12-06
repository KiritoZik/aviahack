import { Package } from "lucide-react";
import { ChoiceField } from "./ChoiceField";
import { useId } from "react";
import type { LotState, Snapshot } from "./contracts";
import { nodeLabel, stamp, tonnes } from "./presentation";

export function selectedLotState(snapshot: Snapshot, lotId?: string) {
  const lots = snapshot.lot_states ?? [];
  return lots.find(lot => lot.lot_id === lotId)
    ?? lots.find(lot => lot.lot_id === snapshot.risk?.lot)
    ?? lots.find(lot => lot.point === snapshot.point && lot.cargo === snapshot.cargo)
    ?? lots[0];
}

function Balance({ values }: { values: Pick<LotState, "obligation_kg" | "accepted_kg" | "remaining_kg"> }) {
  return <dl className="lot-execution-totals" aria-live="polite">
    <div><dt>Обязательство</dt><dd>{tonnes(values.obligation_kg)}</dd></div>
    <div><dt>Принято</dt><dd>{tonnes(values.accepted_kg)}</dd></div>
    <div><dt>Осталось</dt><dd>{tonnes(values.remaining_kg)}</dd></div>
  </dl>;
}

export function LotExecution({ snapshot, selectedLot, onLot, showManifest = false }: {
  snapshot: Snapshot;
  selectedLot?: string;
  onLot: (lot: string) => void;
  showManifest?: boolean;
}) {
  const titleId = useId();
  const lots = snapshot.lot_states ?? [];
  const selected = selectedLotState(snapshot, selectedLot);
  if (!selected) return null;
  // All three columns must come from the same receipt cutoff and the same set of lots.
  const manifest = showManifest && lots.length > 1 ? lots.reduce((sum, lot) => ({
    obligation_kg: sum.obligation_kg + lot.obligation_kg,
    accepted_kg: sum.accepted_kg + lot.accepted_kg,
    remaining_kg: sum.remaining_kg + lot.remaining_kg,
  }), { obligation_kg: 0, accepted_kg: 0, remaining_kg: 0 }) : null;
  const cargoLabels = new Map(snapshot.allocation?.rows.map(row => [row.lot, row.cargo_label]));
  return <>
  <section className="panel lot-execution" aria-labelledby={titleId}>
    <div className="lot-execution-head">
      <h2 id={titleId}>Исполнение партии</h2>
      {lots.length > 1 && <ChoiceField label="Партия" icon={Package} value={selected.lot_id} onChange={onLot}
        options={lots.map((lot, index) => {
          const label = cargoLabels.get(lot.lot_id) ?? `${snapshot.cargos[lot.cargo] ?? lot.cargo} · партия ${index + 1}`;
          return [lot.lot_id, `${label} · ${nodeLabel(lot.point, snapshot.points)} · ${tonnes(lot.obligation_kg)}`];
        })}/>}
    </div>
    <Balance values={selected}/>
    {Object.keys(selected.locations_kg).length > 0 && <details className="carrier-replan-disclosure">
      <summary>Местоположение груза</summary>
      <ul className="carrier-replan-reasons">{Object.entries(selected.locations_kg).map(([node, kg]) => <li key={node}>{nodeLabel(node, snapshot.points)} · {tonnes(kg)}</li>)}</ul>
    </details>}
  </section>
  {manifest && <section className="panel lot-execution manifest-balance" aria-label="Весь манифест">
    <div className="lot-execution-head">
      <h2>Весь манифест</h2><small>Срез на <time dateTime={snapshot.as_of}>{stamp(snapshot.as_of)}</time></small>
    </div>
    <Balance values={manifest}/>
  </section>}
  </>;
}
