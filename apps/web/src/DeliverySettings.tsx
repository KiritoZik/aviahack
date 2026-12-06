import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Box, CalendarDays, Layers, MapPin, X } from "lucide-react";
import { fetchSnapshot } from "./api";
import type { Scenario, Snapshot } from "./contracts";
import { ChoiceField } from "./ChoiceField";
import { date, scenarioContext, time } from "./presentation";

export function parseCutoff(value: string) {
  const parsed = /^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2})(?::(\d{2})(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/i.exec(value);
  if (!parsed) return undefined;
  const [, day, time, seconds = "00", fraction = "", zone] = parsed;
  if (day.startsWith("0000")) return undefined;
  const wallTime = `${day}T${time}:${seconds}`;
  const date = new Date(`${wallTime}Z`);
  const normalized = `${wallTime}${fraction}${zone.toUpperCase().replace(/^([+-]\d{2})(\d{2})$/, "$1:$2")}`;
  const year = new Date(normalized).getUTCFullYear();
  if (year < 1 || year > 9999 || !Number.isFinite(year) || !date.toISOString().startsWith(wallTime)) return undefined;
  return normalized;
}

const cutoffInput = (value: string) => value ? new Date(value).toISOString().slice(0, -1) : "";

export type DeliverySelection = { scenario: string; asOf: string; point: string; cargo: string };

export function DeliverySettings({ catalog, initial, current, invalidDate, apply, close, seasonal }: {
  catalog: Scenario[];
  initial: DeliverySelection;
  current?: Snapshot;
  invalidDate: boolean;
  apply: (selection: DeliverySelection) => void;
  close: () => void;
  seasonal: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [selection, setSelection] = useState(initial);
  const scenario = catalog.find(item => item.id === selection.scenario)!;
  const [custom, setCustom] = useState(invalidDate || !scenario.reference_cutoffs.includes(initial.asOf));
  const [draft, setDraft] = useState(() => cutoffInput(initial.asOf));
  const [error, setError] = useState(invalidDate ? "Проверьте дату и время в ссылке." : "");
  const [loaded, setLoaded] = useState<Snapshot>();
  const source = scenario.id === initial.scenario ? current : loaded?.scenario_id === scenario.id ? loaded : undefined;
  const { point, cargo, asOf } = selection;

  useLayoutEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    if (scenario.id === initial.scenario) return;
    const controller = new AbortController();
    const context = scenarioContext[scenario.id];
    const params = new URLSearchParams({
      as_of: scenario.reference_cutoffs[0], point: scenario.default_point ?? context?.point ?? "",
      cargo: scenario.default_cargo ?? context?.cargo ?? "",
    });
    fetchSnapshot(scenario.id, params.toString(), controller.signal).then(data => {
      if (!controller.signal.aborted) setLoaded(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Не удалось загрузить пункты и грузы. Можно открыть сценарий с исходными параметрами.");
    });
    return () => controller.abort();
  }, [scenario, initial.scenario]);

  function chooseScenario(id: string) {
    const next = catalog.find(item => item.id === id)!;
    const context = scenarioContext[id];
    const value = id === initial.scenario ? initial : {
      scenario: id, asOf: next.reference_cutoffs[0], point: next.default_point ?? context?.point ?? "",
      cargo: next.default_cargo ?? context?.cargo ?? "",
    };
    setSelection(value);
    setCustom(!next.reference_cutoffs.includes(value.asOf));
    setDraft(cutoffInput(value.asOf));
    setError("");
  }

  return <dialog className="dispatch-modal delivery-settings" ref={dialog} aria-labelledby="delivery-title"
    onCancel={close}>
    <header><h2 id="delivery-title">Поставка и дата</h2>
      <button className="dispatch-dismiss" type="button" aria-label="Закрыть настройки" onClick={close}><X size={19}/></button>
    </header>
    <form noValidate onSubmit={event => {
      event.preventDefault();
      const cutoff = custom ? parseCutoff(draft + "Z") : asOf;
      if (!cutoff) { setError("Введите корректную дату и время UTC."); return; }
      apply({ ...selection, asOf: cutoff });
    }}>
      <ChoiceField label="Сценарий" icon={Layers} value={scenario.id} options={catalog.map(s => [s.id, s.label])} onChange={chooseScenario}/>
      {source && <div className="delivery-fields">
        <ChoiceField label="Пункт приёмки" icon={MapPin} value={point} options={Object.entries(source.points)}
          onChange={point => setSelection({ ...selection, point })}/>
        <ChoiceField label="Груз" icon={Box} value={cargo} options={Object.entries(source.cargos)}
          onChange={cargo => setSelection({ ...selection, cargo })}/>
      </div>}
      <ChoiceField label="Срез, UTC" icon={CalendarDays} value={custom ? "custom" : asOf}
        options={[...scenario.reference_cutoffs.map((value): [string, string] => [value, date(value) + " · " + time(value)]), ["custom", "Своя дата и время"]]}
        onChange={value => {
          setCustom(value === "custom");
          setError("");
          if (value !== "custom") { setSelection({ ...selection, asOf: value }); setDraft(cutoffInput(value)); }
        }}/>
      {custom && <label className="choice-field">Дата и время среза, UTC
        <input type="datetime-local" step="0.001" required value={draft}
          onChange={event => { setDraft(event.target.value); setError(""); }}/>
      </label>}
      {error && <p role="alert" className="inline-error">{error}</p>}
      <p className="delivery-hint">В расчёт попадут только сведения, доступные к этому моменту.</p>
      <footer>
        <button type="button" className="dispatch-secondary" onClick={seasonal}>Сезонные сценарии</button>
        <button type="submit" className="dispatch-primary">Применить</button>
      </footer>
    </form>
  </dialog>;
}
