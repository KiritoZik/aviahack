import { useState } from "react";
import type { HydroCheck } from "./contracts";
import { SourceLink } from "./Forecast";
import { date, number, shortDate, stamp } from "./presentation";

const depth = (cm: number | null) => cm === null ? "Нет данных" : `${number.format(cm)} см`;
const passability = (passable: boolean | null) => passable === null ? "Допуск неизвестен" : passable ? "Порог соблюдён" : "Ниже порога";

export function HydroReview({ checks }: { checks: HydroCheck[] }) {
  const [picked, setPicked] = useState<number>();
  const focused = checks.findIndex(check => check.actual_depth_cm !== null && check.required_depth_cm !== null && check.forecast_depth_cm !== null);
  const index = picked ?? Math.max(0, focused);
  const check = checks[index];
  if (!check) return null;

  return <section className="hydro-review" aria-labelledby="hydro-review-title">
    <div className="analysis-section-heading">
      <div><h3 id="hydro-review-title">Прогноз и промер глубины</h3><p>{check.segment}</p></div>
      {check.same_condition !== null && <span className={`badge ${check.same_condition ? "green" : "amber"}`}>
        {check.same_condition ? "Оценка допуска совпала" : "Оценка допуска разошлась"}
      </span>}
    </div>
    {checks.length > 1 && <div className="segmented hydro-switch" role="group" aria-label="Рейс для сравнения">
      {checks.map((entry, order) => <button key={`${entry.path_id}-${entry.target_date}`} type="button" aria-pressed={order === index} onClick={() => setPicked(order)}>
        {entry.path_label} · <time dateTime={entry.target_date}>{shortDate(entry.target_date)}</time>
      </button>)}
    </div>}
    <div aria-live="polite" aria-atomic="true" className="hydro-readout">
      <p className="hydro-date">Глубина на <time dateTime={check.target_date}>{date(check.target_date)}</time></p>
      <dl className="hydro-metrics">
        <div>
          <dt>Прогноз</dt><dd className="hydro-value">{depth(check.forecast_depth_cm)}</dd>
          {check.cautious_depth_cm !== null && <dd>Осторожная оценка <strong>{depth(check.cautious_depth_cm)}</strong></dd>}
          <dd className="hydro-condition">{passability(check.forecast_passable)}</dd>
        </div>
        <div>
          <dt>Фактический промер</dt><dd className="hydro-value">{depth(check.actual_depth_cm)}</dd>
          <dd className="hydro-condition">{passability(check.actual_passable)}</dd>
        </div>
        <div>
          <dt>Порог судна</dt><dd className="hydro-value">{depth(check.required_depth_cm)}</dd>
          <dd>Минимальная глубина</dd>
        </div>
      </dl>
    </div>
    <ul className="analysis-sources" aria-label="Даты и источники глубин">
      {check.forecast_issued_at && <li><span>Выпуск прогноза <time dateTime={check.forecast_issued_at}>{stamp(check.forecast_issued_at)}</time></span>
        {check.forecast_source_ref && <SourceLink source={check.forecast_source_ref} label="Данные прогноза"/>}
      </li>}
      {check.actual_available_at && <li><span>Промер доступен с <time dateTime={check.actual_available_at}>{stamp(check.actual_available_at)}</time></span>
        {check.actual_source_ref && <SourceLink source={check.actual_source_ref} label="Источник промера"/>}
      </li>}
    </ul>
    {check.historical_mae_cm !== null && <div className="hydro-quality">
      <h4>Средняя абсолютная ошибка по архиву</h4>
      <dl>
        <div><dt>Модель «Северный Альянс»</dt><dd>{depth(check.historical_mae_cm)}</dd></div>
        <div><dt>Последний известный промер</dt><dd>{depth(check.persistence_mae_cm)}</dd></div>
        <div><dt>Пар для сравнения</dt><dd>{number.format(check.n)}</dd></div>
      </dl>
    </div>}
  </section>;
}
