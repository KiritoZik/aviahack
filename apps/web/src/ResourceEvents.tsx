import { useEffect, useRef, useState, type FormEvent } from "react";
import { carrierRequest } from "./carrier-api";
import { SourceLink } from "./Forecast";
import { stamp } from "./presentation";

type Period = { start: string; end: string };

export interface ResourceEvent {
  id: string;
  resource_id: string;
  validity: Period;
  source_ref: string;
  known_at: string;
  received_at: string;
  availability_basis: "server_receipt" | "replay_clock";
}

interface Register {
  resources: { id: string; carrier: string; available: Period }[];
  events: ResourceEvent[];
}

function clock(value: string) {
  const instant = new Date(value + "Z");
  return Number.isNaN(instant.valueOf()) ? "" : instant.toISOString();
}

function describe(error: unknown) {
  return error instanceof Error ? error.message : "Не удалось выполнить операцию.";
}

export function ResourceEvents({ scenarioId, asOf, token, snapshotId, disabled, onEvent }: {
  scenarioId: string; asOf: string; token: string; snapshotId?: string;
  disabled: boolean; onEvent: (event: ResourceEvent) => void;
}) {
  const [open, setOpen] = useState(false);
  const [register, setRegister] = useState<{ key: string; result?: Register; error?: string }>();
  const [retry, setRetry] = useState(0);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const [trainingClock, setTrainingClock] = useState(false);
  const mutation = useRef<AbortController | null>(null);
  const query = new URLSearchParams({ scenario_id: scenarioId, as_of: asOf });
  if (snapshotId) query.set("snapshot_id", snapshotId);
  const key = query.toString();
  useEffect(() => () => { mutation.current?.abort(); }, []);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    carrierRequest<Register>(`/resource-events?${key}`, token, undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setRegister({ key, result });
    }).catch(error => {
      if (!controller.signal.aborted) setRegister({ key, error: describe(error) });
    });
    return () => controller.abort();
  }, [open, key, retry, token]);

  const current = register?.key === key ? register : undefined;
  const result = current?.result;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mutation.current || disabled) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const get = (field: string) => String(values.get(field) ?? "").trim();
    const start = clock(get("start"));
    const end = clock(get("end"));
    const knownAt = clock(get("known_at"));
    const source = get("source_ref");
    setFailure("");
    setNotice("");
    if (!start || !end || start >= end || !source || (trainingClock && !knownAt)) {
      setFailure("Укажите основание и корректный интервал недоступности.");
      return;
    }
    const controller = new AbortController();
    mutation.current = controller;
    setSaving(true);
    try {
      const recorded = await carrierRequest<ResourceEvent>("/resource-events", token, {
        scenario_id: scenarioId,
        resource_id: get("resource_id"),
        validity: { start, end },
        source_ref: source,
        ...(trainingClock && { known_at: knownAt, use_registration_clock: false }),
      }, controller.signal);
      if (controller.signal.aborted) return;
      setNotice(`Отказ зарегистрирован. Доступен с ${stamp(recorded.known_at)}.`);
      setRetry(value => value + 1);
      onEvent(recorded);
    } catch (error) {
      if (!controller.signal.aborted) setFailure(describe(error));
    } finally {
      mutation.current = null;
      if (!controller.signal.aborted) setSaving(false);
    }
  }

  return <details className="carrier-replan-disclosure" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Отказ ресурса</summary>
    {open && <>
      {!current ? <p role="status">Загрузка ресурсов…</p>
        : current.error ? <p role="alert">{current.error} <button type="button" className="small-button" onClick={() => {
          setRegister(undefined); setRetry(value => value + 1);
        }}>Повторить</button></p>
        : !result?.resources.length ? <p>На срезе нет ресурсов для регистрации отказа.</p>
        : <form onSubmit={submit}>
          <fieldset className="carrier-replan-form" disabled={saving || disabled}>
            <label className="carrier-replan-field">Ресурс<select name="resource_id" required>{result.resources.map(resource =>
              <option value={resource.id} key={resource.id}>{resource.carrier}</option>)}</select></label>
            <label className="carrier-replan-field">Недоступен с, UTC<input name="start" type="datetime-local" step="1" required/></label>
            <label className="carrier-replan-field">Недоступен до, UTC<input name="end" type="datetime-local" step="1" required/></label>
            <label className="carrier-replan-field">Причина или документ<input name="source_ref" maxLength={500} required/></label>
            {scenarioId.includes("-copy-") && <label className="carrier-replan-wide"><input type="checkbox" checked={trainingClock} onChange={event => setTrainingClock(event.target.checked)}/> Учебное событие в прошлом</label>}
            {trainingClock && <label className="carrier-replan-field">Доступность учебного события, UTC<input name="known_at" type="datetime-local" step="1" required/></label>}
            <div className="carrier-replan-actions carrier-replan-wide">
              <button type="submit" className="button primary">{saving ? "Запись…" : "Зарегистрировать отказ"}</button>
              <span className="carrier-replan-context">Расчёт проверит рейсы на интервале отказа. Сохранённое решение доступно в журнале.</span>
            </div>
          </fieldset>
        </form>}
      {failure && <p className="inline-error" role="alert">{failure}</p>}
      {notice && <p role="status">{notice}</p>}
      {Boolean(result?.events.length) && <ul className="carrier-replan-reasons" aria-label="Отказы, доступные к срезу">{result?.events.map(event => <li key={event.id}>
        {result.resources.find(resource => resource.id === event.resource_id)?.carrier ?? "Ресурс"} · {stamp(event.validity.start)} — {stamp(event.validity.end)} · доступно с {stamp(event.known_at)} · <SourceLink source={event.source_ref} label="Основание"/>
      </li>)}</ul>}
    </>}
  </details>;
}
