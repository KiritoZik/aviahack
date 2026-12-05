import { useId } from "react";
import type { Snapshot } from "./contracts";
import { nodeLabel, tonnes } from "./presentation";

export function selectedLotState(snapshot: Snapshot, lotId?: string) {
  const lots = snapshot.lot_states ?? [];
  return lots.find(lot => lot.lot_id === lotId)
    ?? lots.find(lot => lot.lot_id === snapshot.risk?.lot)
    ?? lots.find(lot => lot.point === snapshot.point && lot.cargo === snapshot.cargo)
    ?? lots[0];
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
  const manifest = showManifest ? lots.filter(lot => lot.point === snapshot.point && lot.cargo === snapshot.cargo) : [];
  const cargoLabels = new Map(snapshot.allocation?.rows.map(row => [row.lot, row.cargo_label]));
  return <section className="panel lot-execution" aria-labelledby={titleId}>
    <div className="lot-execution-head">
      <h2 id={titleId}>Исполнение партии</h2>
      {lots.length > 1 && <label className="carrier-replan-field">Партия
        <select value={selected.lot_id} onChange={event => onLot(event.target.value)}>{lots.map((lot, index) => <option value={lot.lot_id} key={lot.lot_id}>
          {cargoLabels.get(lot.lot_id) ?? `${snapshot.cargos[lot.cargo] ?? lot.cargo} · партия ${index + 1}`} · {nodeLabel(lot.point, snapshot.points)} · {tonnes(lot.obligation_kg)}
        </option>)}</select>
      </label>}
    </div>
    <dl className="lot-execution-totals" aria-live="polite">
      <div><dt>Обязательство</dt><dd>{tonnes(selected.obligation_kg)}</dd></div>
      <div><dt>Принято</dt><dd>{tonnes(selected.accepted_kg)}</dd></div>
      <div><dt>Осталось</dt><dd>{tonnes(selected.remaining_kg)}</dd></div>
    </dl>
    {manifest.length > 1 && <p className="carrier-replan-context">
      Весь манифест · принято {tonnes(manifest.reduce((sum, lot) => sum + lot.accepted_kg, 0))} · осталось {tonnes(manifest.reduce((sum, lot) => sum + lot.remaining_kg, 0))}
    </p>}
    {Object.keys(selected.locations_kg).length > 0 && <details className="carrier-replan-disclosure">
      <summary>Местоположение груза</summary>
      <ul className="carrier-replan-reasons">{Object.entries(selected.locations_kg).map(([node, kg]) => <li key={node}>{nodeLabel(node, snapshot.points)} · {tonnes(kg)}</li>)}</ul>
    </details>}
  </section>;
}
