import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Option, Snapshot } from "./contracts";
import { DecisionLog } from "./DecisionLog";
import { tripLabel } from "./dispatch-presentation";
import { optionStatus, stamp, tonnes } from "./presentation";
import "./dispatch-decision.css";

export function DispatchDecision({ snapshot, selected, applied, onApply, onClose }: {
  snapshot: Snapshot;
  selected: Option | null;
  applied: Option | null;
  onApply: (option: Option) => void;
  onClose: () => void;
}) {
  const modal = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const detailId = useId();
  const baseline = snapshot.risk?.baseline;
  const options = baseline && snapshot.risk
    ? [baseline, ...snapshot.risk.options.filter(option => option.status === "feasible")]
    : [];
  const startingChoice = options.find(option => option.id === selected?.id)
    ?? options.find(option => option.id === applied?.id)
    ?? baseline;
  const [workingId, setWorkingId] = useState(startingChoice?.id ?? "");
  const workingOption = options.find(option => option.id === workingId);
  const currentPlan = applied ?? baseline;
  const journalOption = selected ?? applied;

  useEffect(() => {
    const dialog = modal.current;
    if (!dialog) return;
    const opener = document.activeElement;
    dialog.showModal();
    closeButton.current?.focus();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);

  return createPortal(<dialog
    ref={modal}
    className="dispatch-decision"
    aria-labelledby={titleId}
    aria-describedby={detailId}
    onCancel={event => {
      event.preventDefault();
      onClose();
    }}
  >
    <header className="dispatch-decision-header">
      <div>
        <h2 id={titleId}>Выбор рейса для расчёта</h2>
        <p id={detailId}>Выбранный рейс используется в расчёте этой вкладки. Брони оформляются в перепланировании.</p>
      </div>
      <button ref={closeButton} type="button" className="small-button" onClick={onClose}>Закрыть</button>
    </header>
    <dl className="dispatch-decision-context">
      <div><dt>Срез</dt><dd><time dateTime={snapshot.as_of}>{stamp(snapshot.as_of)}</time></dd></div>
      <div><dt>Получатель и груз</dt><dd>{snapshot.points[snapshot.point] ?? snapshot.point} · {snapshot.cargos[snapshot.cargo] ?? snapshot.cargo}</dd></div>
      {currentPlan && <div><dt>План в расчёте</dt><dd>{tripLabel(currentPlan)}</dd></div>}
      {selected && <div><dt>Рейс в предпросмотре</dt><dd>{tripLabel(selected)} <span>({selected.id})</span><small>{optionStatus[selected.status]} · {tonnes(selected.kg)}</small></dd></div>}
    </dl>
    {options.length > 0 && <form className="decision-form dispatch-plan-form" onSubmit={event => {
      event.preventDefault();
      if (workingOption) onApply(workingOption);
    }}>
      <label>Рейс в расчёте<select value={workingId} onChange={event => setWorkingId(event.target.value)}>
        {options.map(option => <option key={option.id} value={option.id}>
          {option.id === baseline?.id ? `Исходный план · ${tripLabel(option)}` : `${tripLabel(option)} · ${tonnes(option.kg)}`}
        </option>)}
      </select></label>
      <button type="submit" className="button primary" disabled={!workingOption}>Применить к расчёту</button>
    </form>}
    <details className="dispatch-journal">
      <summary>Записать решение в журнал</summary>
      <p>Выбранное диспетчером действие сохраняется в журнале пилота в базе данных.</p>
      {!selected && journalOption && <p>Рейс в записи — {tripLabel(journalOption)} ({journalOption.id}).</p>}
      <DecisionLog key={`${snapshot.snapshot_id}/${journalOption?.id ?? "none"}`} snapshot={snapshot} selected={journalOption} embedded/>
    </details>
  </dialog>, document.body);
}
