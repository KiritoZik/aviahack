import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { Option, Snapshot, Strategy } from "./contracts";
import { tripLabel } from "./dispatch-presentation";
import { rub, stamp, strategyLabel, tonnes } from "./presentation";
import "./decision-log.css";

const actions = {
  follow_recommendation: "Выбрана рекомендация",
  keep_baseline: "Сохранён исходный план",
  other: "Принято другое решение",
  defer: "Решение отложено",
};
type DecisionAction = keyof typeof actions;
type RecommendationChoice = "individual" | `contingency_${Strategy["strategy"]}`;

interface Comparison {
  lot: string;
  baseline_label: string;
  baseline_kg: number | null;
  recommendation: Strategy | null;
  recommendation_label: string | null;
  contingency: NonNullable<Snapshot["contingency"]> | null;
}

interface Entry {
  client_id: string;
  actor: string;
  action: DecisionAction;
  recommendation_choice: RecommendationChoice | null;
  reason: string;
  comparison: Comparison;
  created_at: string;
}

interface Journal {
  comparison: Comparison;
  comparison_digest: string;
  entries: Entry[];
}

const errors: Record<string, string> = {
  pilot_unavailable: "Журнал пилота недоступен.",
  pilot_authentication_required: "Проверьте ключ локального пилота.",
  pilot_snapshot_changed: "Срез изменился. Откройте актуальный снимок.",
  pilot_comparison_changed: "Расчёт обновился. Откройте журнал заново и проверьте рекомендацию.",
  pilot_client_id_conflict: "Эта попытка уже связана с другим решением. Откройте журнал заново.",
  pilot_recommendation_unavailable: "Выбранный вариант недоступен на этом срезе.",
};

async function pilotRequest<T>(url: string, token: string, body?: object): Promise<T> {
  const response = await fetch(url, {
    method: body ? "POST" : "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body && { "Content-Type": "application/json" }),
    },
    body: body && JSON.stringify(body),
    cache: "no-store",
  });
  if (response.ok) return response.json();
  const payload = await response.json().catch(() => undefined);
  const detail = payload?.detail;
  throw new Error(typeof detail === "string" && errors[detail]
    ? errors[detail]
    : "Журнал не ответил. Повторите попытку.");
}

function recommended(comparison: Comparison) {
  const route = comparison.recommendation;
  return route
    ? `${comparison.recommendation_label ?? route.path_id} · ${tonnes(route.deadline_kg)} к сроку · ${rub(route.total_cost_rub)}`
    : "Одиночного варианта к этому срезу нет";
}

function availableRecommendations(comparison: Comparison) {
  const choices: { id: RecommendationChoice; label: string }[] = [];
  if (comparison.recommendation) choices.push({ id: "individual", label: `Одиночный рейс · ${recommended(comparison)}` });
  const contingency = comparison.contingency;
  if (contingency?.status === "proposal") {
    for (const plan of contingency.plans.filter(item => item.moves.length > 0)) {
      const routes = plan.moves.map(move => {
        const path = contingency.candidates.find(item => item.path_id === move.path_id);
        return `${path?.label ?? move.path_id} ${tonnes(move.kg)}`;
      });
      choices.push({
        id: `contingency_${plan.strategy}`,
        label: `${strategyLabel[plan.strategy]} · ${routes.join(" + ")} · ${tonnes(plan.deadline_kg)} к сроку · ${rub(plan.transport_cost_rub)} за рейсы`,
      });
    }
  }
  return choices;
}

export function DecisionLog({ snapshot, selected, embedded = false }: {
  snapshot: Snapshot;
  selected?: Option | null;
  embedded?: boolean;
}) {
  const [keyDraft, setKeyDraft] = useState("");
  const [token, setToken] = useState("");
  const [journal, setJournal] = useState<Journal>();
  const [action, setAction] = useState<DecisionAction | "">("");
  const [choice, setChoice] = useState<RecommendationChoice | "">("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const pending = useRef<{ id: string; fingerprint: string }>(null);
  const actionInput = useRef<HTMLSelectElement>(null);
  const connected = journal !== undefined;
  useEffect(() => {
    if (embedded && connected) actionInput.current?.focus();
  }, [embedded, connected]);

  if (!snapshot.revision || !snapshot.risk) {
    return embedded ? <p className="muted">Запись решения недоступна для этого среза.</p> : null;
  }

  const url = `/api/v1/scenarios/${encodeURIComponent(snapshot.scenario_id)}/pilot-log`;
  const slice = {
    revision: snapshot.revision,
    snapshot_id: snapshot.snapshot_id,
    as_of: snapshot.as_of,
    point: snapshot.point,
    cargo: snapshot.cargo,
  };
  const choices = journal ? availableRecommendations(journal.comparison) : [];
  const otherRoute = selected && selected.id !== snapshot.risk.baseline.id && selected.id !== journal?.comparison.recommendation?.path_id
    ? selected
    : null;
  const routeNote = action === "other" && otherRoute ? `Рейс ${tripLabel(otherRoute)} (${otherRoute.id}).\n` : "";
  const maxReasonLength = 1000 - routeNote.length;
  const canRecord = Boolean(action && reason.trim() && reason.trim().length <= maxReasonLength && (action !== "follow_recommendation" || choice));

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const enteredKey = keyDraft.trim();
    if (busy || !enteredKey) return;
    setBusy(true);
    setError("");
    try {
      const filters = new URLSearchParams(slice);
      const current = await pilotRequest<Journal>(`${url}?${filters}`, enteredKey);
      setJournal(current);
      setToken(enteredKey);
      setKeyDraft("");
      if (selected) {
        if (selected.id === current.comparison.recommendation?.path_id) {
          setAction("follow_recommendation");
          setChoice("individual");
        } else {
          setAction(selected.id === snapshot.risk?.baseline.id ? "keep_baseline" : "other");
          setChoice("");
        }
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось открыть журнал.");
    } finally {
      setBusy(false);
    }
  }

  function disconnect() {
    setJournal(undefined);
    setToken("");
    setError("");
    setSaved(false);
  }

  async function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !journal || !canRecord) return;
    const decision = {
      ...slice,
      comparison_digest: journal.comparison_digest,
      action,
      recommendation_choice: action === "follow_recommendation" ? choice : null,
      reason: routeNote + reason.trim(),
    };
    const fingerprint = JSON.stringify(decision);
    const clientId = pending.current?.fingerprint === fingerprint ? pending.current.id : crypto.randomUUID();
    pending.current = { id: clientId, fingerprint };
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const entry = await pilotRequest<Entry>(url, token, { ...decision, client_id: clientId });
      setJournal({ ...journal, entries: [entry, ...journal.entries.filter(row => row.client_id !== entry.client_id)].slice(0, 50) });
      pending.current = null;
      setAction("");
      setChoice("");
      setReason("");
      setSaved(true);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось записать решение.");
    } finally {
      setBusy(false);
    }
  }

  const content = <div className="decision-log-body">
        {journal ? <>
          <dl className="decision-compare">
            <div><dt>Партия</dt><dd>{journal.comparison.lot}</dd></div>
            <div><dt>Исходный план · модель</dt><dd>{journal.comparison.baseline_label} · {journal.comparison.baseline_kg === null ? "объём неизвестен" : `${tonnes(journal.comparison.baseline_kg)} к сроку`}</dd></div>
            <div><dt>Одиночный рейс · наибольшая доставка</dt><dd>{recommended(journal.comparison)}</dd></div>
            {journal.comparison.contingency?.status === "proposal" && <div><dt>Комбинированные варианты · учебный расчёт</dt><dd>{choices.filter(item => item.id !== "individual").map(item => <p key={item.id}>{item.label}</p>)}</dd></div>}
          </dl>
          {!embedded && <p className="muted">Запишите уже принятое решение. Запись хранится в журнале пилота, бронирование оформляется отдельно.</p>}
          <form onSubmit={record} className="decision-form">
            <label>Фактическое решение<select ref={actionInput} required value={action} onChange={event => {
              setAction(event.target.value as DecisionAction | "");
              setChoice("");
            }} disabled={busy}>
              <option value="">Выберите решение</option>
              {Object.entries(actions).map(([value, name]) => <option key={value} value={value} disabled={value === "follow_recommendation" && choices.length === 0}>{name}</option>)}
            </select></label>
            {action === "follow_recommendation" && <label>Выбранная рекомендация<select required value={choice} onChange={event => setChoice(event.target.value as RecommendationChoice | "")} disabled={busy}>
              <option value="">Выберите вариант</option>
              {choices.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select></label>}
            <label>Причина<textarea required maxLength={Math.max(0, maxReasonLength)} value={reason} onChange={event => setReason(event.target.value)} disabled={busy} rows={3}/></label>
            {routeNote && <p className="muted">К причине добавится название рейса и его идентификатор.</p>}
            {reason.trim().length > maxReasonLength && <p className="inline-error">Сократите причину с учётом записи о рейсе.</p>}
            <div className="decision-buttons"><button type="submit" className="button primary" disabled={busy || !canRecord}>{busy ? "Сохранение…" : "Записать решение"}</button>{!embedded && <button type="button" className="small-button" disabled={busy} onClick={disconnect}>Закрыть доступ</button>}</div>
          </form>
          {saved && <p role="status">Решение записано.</p>}
          {journal.entries.length > 0 && <ul className="decision-entries" aria-label="Решения по этому срезу">{journal.entries.map(entry => <li key={entry.client_id}>
            <strong>{actions[entry.action]}</strong><span>{entry.actor} · <time dateTime={entry.created_at}>{stamp(entry.created_at)}</time></span>
            <p>{entry.reason}</p>
            {entry.recommendation_choice ? <small>Выбранный расчёт — {availableRecommendations(entry.comparison).find(item => item.id === entry.recommendation_choice)?.label}</small>
              : <ul>{availableRecommendations(entry.comparison).map(item => <li key={item.id}><small>{item.label}</small></li>)}</ul>}
          </li>)}</ul>}
        </> : <form onSubmit={connect} className="decision-form">
          <label>Ключ локального пилота<input type="password" autoComplete="off" required value={keyDraft} onChange={event => setKeyDraft(event.target.value)} disabled={busy}/></label>
          <button type="submit" className="small-button" disabled={busy || !keyDraft.trim()}>{busy ? "Проверка…" : embedded ? "Войти" : "Открыть журнал"}</button>
        </form>}
        {error && <p role="alert" className="inline-error">{error}</p>}
    </div>;

  if (embedded) return content;
  return <section className="panel decision-log" aria-labelledby="pilot-log-title">
    <details>
      <summary id="pilot-log-title">Журнал теневого пилота</summary>
      {content}
    </details>
  </section>;
}
