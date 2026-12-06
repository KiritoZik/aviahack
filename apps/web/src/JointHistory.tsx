import { compareCosts, PlanEffect } from "./PlanEffect";
import { useEffect, useId, useState } from "react";
import { CarrierRequestError, carrierPlanLabels, carrierRequest, getStoredReplay, readCarrierToken, saveCarrierToken } from "./carrier-api";
import type { CarrierLink, ConfirmedCosts, Plan } from "./carrier-api";
import { SourceLink } from "./Forecast";
import { rub, stamp, tonnes } from "./presentation";

type StoredReplay = Awaited<ReturnType<typeof getStoredReplay>>;

function PlanTotals({ title, plan, confirmedCost }: { title: string; plan: Plan; confirmedCost?: number | null }) {
  return <div>
    <h3>{title}</h3>
    <dl className="short-data">
      <div><dt>К сроку</dt><dd>{tonnes(plan.delivered_kg)}</dd></div>
      <div><dt>Остаток к сроку</dt><dd>{tonnes(plan.remaining_kg)}</dd></div>
      <div><dt>Прямые затраты</dt><dd>{rub(plan.direct_cost_rub)}</dd></div>
      <div><dt>Полная модельная стоимость</dt><dd>{rub(plan.total_cost_rub)}</dd></div>
      <div><dt>Подтверждённые расходы</dt><dd>{confirmedCost == null ? "Нет данных" : rub(confirmedCost)}</dd></div>
    </dl>
  </div>;
}

export function JointHistory({ link, outcomeRevision }: { link: CarrierLink; outcomeRevision?: string }) {
  const titleId = useId();
  const [token, setToken] = useState(readCarrierToken);
  const [keyDraft, setKeyDraft] = useState("");
  const [stored, setStored] = useState<StoredReplay>();
  const [expenseResponse, setExpenseResponse] = useState<{ decisionId: string; revision: string; costs?: ConfirmedCosts }>();
  const [failure, setFailure] = useState<{ status?: number; message: string }>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    setFailure(undefined);
    getStoredReplay(link, token, controller.signal).then(result => {
      if (!controller.signal.aborted) setStored(result);
    }).catch(error => {
      if (!controller.signal.aborted) setFailure({
        status: error instanceof CarrierRequestError ? error.status : undefined,
        message: error instanceof Error ? error.message : "Не удалось открыть сохранённый расчёт.",
      });
    });
    return () => controller.abort();
  }, [link, retry, token]);

  const decisionId = stored?.decision?.id;
  useEffect(() => {
    if (!token || !decisionId || !outcomeRevision) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ outcome_revision: outcomeRevision });
    const path = `/decisions/${encodeURIComponent(decisionId)}/confirmed-costs?${params}`;
    carrierRequest<ConfirmedCosts>(path, token, undefined, controller.signal).then(costs => {
      if (!controller.signal.aborted) setExpenseResponse({ decisionId, revision: outcomeRevision, costs });
    }).catch(() => {
      if (!controller.signal.aborted) setExpenseResponse({ decisionId, revision: outcomeRevision });
    });
    return () => controller.abort();
  }, [decisionId, outcomeRevision, token]);

  const reporting = expenseResponse?.decisionId === decisionId && expenseResponse?.revision === outcomeRevision ? expenseResponse : undefined;
  const costs = reporting?.costs;
  const paid = costs?.documents.length ? costs.confirmed_cost_rub : null;
  const result = stored?.run.preview.after;
  const proposal = stored?.decision?.plan ?? result?.plans.find(plan => plan.strategy === "critical") ?? result?.plans[0];
  function downloadCosts() {
    if (!stored?.decision || !result || !proposal || !costs) return;
    const report = {
      decision_id: stored.decision.id, scenario_id: stored.decision.scenario_id, snapshot_id: stored.run.snapshot_id, as_of: stored.run.preview.as_of,
      basis: "Исходный и выбранный планы на одном срезе. Эффект равен снижению полной модельной стоимости.",
      ...compareCosts(result.baseline, proposal),
      road_limits: result.trips.flatMap(trip => trip.leg_limits ?? []).filter(leg => leg.limit_kind === "road"),
      outcome_revision: costs.outcome_revision, documents: costs.documents, confirmed_cost_rub: paid,
      payment_status: paid == null ? "Нет данных" : "По документам об оплате",
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2) + "\n"], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.download = "ArcticFlow-costs-" + stored.decision.id.slice(-12) + ".json";
    anchor.href = url;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section className="history-basis" aria-labelledby={titleId}>
    <h3 className="subheading" id={titleId}>Сохранённое сравнение общего рейса</h3>
    {!token || failure?.status === 401 ? <form className="carrier-replan-links" onSubmit={event => {
      event.preventDefault();
      if (!keyDraft.trim()) return;
      saveCarrierToken(keyDraft.trim());
      setToken(keyDraft.trim());
      setKeyDraft("");
      setRetry(value => value + 1);
    }}>
      {failure && <p role="alert" className="inline-error">{failure.message}</p>}
      <label className="carrier-replan-field">Ключ локального пилота<input type="password" autoComplete="off" required
        value={keyDraft} onChange={event => setKeyDraft(event.target.value)}/></label>
      <button className="button primary" type="submit">Открыть сохранённое сравнение</button>
    </form> : failure ? <p role="alert" className="inline-error">
      {failure.status === 404 ? "На этом снимке нет готового расчёта." : failure.message}
      {" "}<button className="small-button" type="button" onClick={() => setRetry(value => value + 1)}>Повторить загрузку</button>
    </p> : stored && result ? <>
      <p className="muted">Оба варианта рассчитаны по одним входам. Срез <time dateTime={stored.run.preview.as_of}>{stamp(stored.run.preview.as_of)}</time>.</p>
      {proposal && <p className="muted">{stored.decision ? "Сохранённый выбор диспетчера" : "Рекомендация"} · {carrierPlanLabels[proposal.strategy]}</p>}
      <div className="history-results">
        <PlanTotals title="Продолжение утверждённых назначений" plan={result.baseline}/>
        {proposal ? <PlanTotals title={stored.decision ? "Выбранный план" : "Предложенный план"} plan={proposal} confirmedCost={paid}/>
          : <p className="muted">Готового варианта перепланирования нет.</p>}
      </div>
      {reporting && !costs && <p role="status" className="muted">Подтверждённые расходы не удалось загрузить.</p>}
      {Boolean(costs?.documents.length) && <details className="detail history-basis">
        <summary>Документы об оплате</summary>
        <dl className="short-data">{costs?.documents.map(doc => <div key={doc.document_id}>
          <dt><strong>{doc.document_id}</strong><br/><SourceLink source={doc.source_ref} label="Основание платежа"/>
            <br/>Оплачено <time dateTime={doc.paid_at}>{stamp(doc.paid_at)}</time>
            <br/>Доступно с <time dateTime={doc.known_at}>{stamp(doc.known_at)}</time>
          </dt>
          <dd>{rub(doc.amount_rub)}</dd>
        </div>)}</dl>
      </details>}
      {proposal && result.status !== "conditional" && <>
        <PlanEffect baseline={result.baseline} chosen={proposal}/>
        {stored.decision && costs && <button type="button" className="small-button" onClick={downloadCosts}>Скачать сравнение затрат</button>}
      </>}
    </> : <p role="status" className="muted">Загрузка сохранённого расчёта…</p>}
  </section>;
}
