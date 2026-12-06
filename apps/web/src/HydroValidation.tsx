import type { HydroValidationRow } from "./contracts";
import { SourceLink } from "./Forecast";
import { number, shortDate, stamp } from "./presentation";

const value = (cm: number | null) => cm === null ? "—" : number.format(cm);

export function HydroValidation({ rows }: { rows: HydroValidationRow[] }) {
  if (!rows.length) return null;
  const groups = new Map<string, HydroValidationRow[]>();
  for (const row of rows) {
    const key = `${row.segment}/${row.forecast_issued_at}`;
    const group = groups.get(key) ?? [];
    group.push(row);
    groups.set(key, group);
  }

  return <section className="hydro-review hydro-validation" aria-labelledby="hydro-validation-title">
    <div className="analysis-section-heading"><div>
      <h3 id="hydro-validation-title">Проверка прогноза по горизонтам</h3>
      <p>Горизонт отсчитан от даты последнего промера в выпуске. MAE прогноза и инерции посчитаны на общих архивных датах. Поздние промеры проверяют конкретный выпуск.</p>
    </div></div>
    {[...groups].map(([key, group]) => {
      const { segment, forecast_issued_at, forecast_source_ref } = group[0];
      return <div key={key} className="hydro-validation-group">
        <p><strong>{segment}</strong> · выпуск <time dateTime={forecast_issued_at}>{stamp(forecast_issued_at)}</time> · <SourceLink source={forecast_source_ref} label="Данные выпуска"/></p>
        <div className="table-wrap" role="region" aria-label={`Ошибки прогнозов. ${segment}`} tabIndex={0}>
          <table><thead><tr>
            <th scope="col">Дата</th><th scope="col">Горизонт, сут.</th><th scope="col">Прогноз, см</th>
            <th scope="col">Промер, см</th><th scope="col">Ошибка даты, см</th>
            <th scope="col">MAE модели, см</th><th scope="col">MAE инерции, см</th><th scope="col">Пар в архиве</th>
          </tr></thead>
          <tbody>{group.map(row => <tr key={row.target_date}>
            <th scope="row"><time dateTime={row.target_date}>{shortDate(row.target_date)}</time></th>
            <td>{row.horizon_days}</td><td>{value(row.forecast_depth_cm)}</td>
            <td>{row.actual_depth_cm === null ? "Нет промера" : <>
              {value(row.actual_depth_cm)}
              {row.actual_available_at && <><br/><small>с <time dateTime={row.actual_available_at}>{stamp(row.actual_available_at)}</time></small></>}
              {row.actual_source_ref && <><br/><SourceLink source={row.actual_source_ref} label="Промер"/></>}
            </>}</td>
            <td>{value(row.absolute_error_cm)}</td><td>{value(row.historical_mae_cm)}</td>
            <td>{value(row.persistence_mae_cm)}</td><td>{row.n}</td>
          </tr>)}</tbody></table>
        </div>
      </div>;
    })}
  </section>;
}
