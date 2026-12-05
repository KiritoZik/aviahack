import { useEffect, useState } from "react";
import type { Evidence, Snapshot } from "./contracts";
import { SourceLink } from "./Forecast";
import { date, number, stamp } from "./presentation";

interface ArchiveSource {
  source_ref: string;
  credit: string;
  license: string;
  available_at: string;
}

interface Metric {
  horizon_days: number;
  train_pairs: number;
  test_pairs: number;
  test_seasons: number[];
  ridge_mae_m3s: number;
  persistence_mae_m3s: number;
  ridge_rmse_m3s: number;
  persistence_rmse_m3s: number;
}

interface Research {
  archive_id: string;
  coverage: {
    weather_stations: number;
    stations_with_2026: number;
    marine_charts: number;
    marine_layers: number;
    labelled_river_ice_seasons: number;
    ice_source_ref: string;
    station_source_ref: string;
  };
  weather: {
    location: string;
    latitude: number;
    longitude: number;
    hours: number;
    first_day: string;
    last_day: string;
    source: ArchiveSource;
    days: Array<{ day: string; hours: number; tavg_c: number | null; precip_mm: number | null; wind_m_s: number | null }>;
  };
  discharge: {
    location: string;
    station_code: string;
    days: number;
    approved_days: number;
    first_day: string;
    last_day: string;
    recent_values: Array<{ day: string; value_m3s: number; flag: "A" | "P" }>;
    source: ArchiveSource;
    train_years: [number, number];
    test_years: [number, number];
    benchmark: Metric[];
  };
  weather_available_at_cutoff: boolean;
  discharge_available_at_cutoff: boolean;
}

interface IceWeatherScenario {
  scenario_id: string;
  weight: number;
  calibration_status: string;
  known_at: string;
  weather_lead_hours: number;
  valid_until: string;
  air_temp_min_c: number | null;
  air_temp_max_c: number | null;
  wind_m_s: number;
  wind_source_ref?: string;
  precip_6h_mean_mm: number | null;
  ice_reason: string | null;
  source_ref: string;
}

interface WaterwayEvidence {
  release_id: string;
  source_url: string;
  availability_basis: string;
  publication_as_listed?: string;
  known_at: string;
  segment: string;
  validity: { start: string; end: string };
  validity_end_known?: boolean;
  measure: "minimum_depth_cm" | "minimum_stage_cm" | "measured_depth" | "first_floating_ice" | "stable_ice_onset" | "draft_restriction";
  value: number | string | null;
  unit: string;
  restriction: string;
}

const waterwayLabels: Record<WaterwayEvidence["measure"], string> = {
  minimum_depth_cm: "Минимум глубины на декаду",
  minimum_stage_cm: "Минимум уровня на декаду",
  measured_depth: "Промер глубины",
  first_floating_ice: "Первые плавучие формы льда",
  stable_ice_onset: "Начало устойчивого ледообразования",
  draft_restriction: "Ограничение по осадке",
};

function WaterwayRecords({ records, title }: { records: WaterwayEvidence[]; title: string }) {
  if (!records.length) return null;
  return <details className="detail"><summary>{title}</summary>
    {records.map((item, index) => <article className="evidence-item" key={`${item.release_id}/${item.segment}/${item.measure}/${index}`}>
      <h3>{waterwayLabels[item.measure]}{item.value !== null && ` · ${item.value}${typeof item.value === "number" ? ` ${item.unit}` : ""}`}</h3>
      <p>{item.segment} · {stamp(item.validity.start)}{item.validity_end_known === false
        ? " · конец периода не указан" : ` — ${stamp(item.validity.end)}`}</p>
      <p>{item.restriction} {item.publication_as_listed && `Отметка источника ${item.publication_as_listed.replace("T", " ")}. `}
        Доступно с {stamp(item.known_at)}. {item.availability_basis}</p>
      <SourceLink source={item.source_url}/>
    </article>)}
  </details>;
}

function IceWeatherScenarios({ scenarios, scenarioWeather }: { scenarios: IceWeatherScenario[]; scenarioWeather: boolean }) {
  if (!scenarios.length) return null;
  return <details className="detail"><summary>Сценарии льдообразования</summary>
    <p>Горизонт отсчитан от времени выпуска{scenarioWeather ? "" : " GEFS"}. {scenarios[0].calibration_status}</p>
    <div className="table-wrap"><table>
      <thead><tr><th scope="col">Горизонт</th><th scope="col">Член / вес</th><th scope="col">Воздух, °C</th><th scope="col">Ветер, м/с</th><th scope="col">Осадки за 6 ч, мм</th><th scope="col">Оценка льда</th></tr></thead>
      <tbody>{[...scenarios].sort((a, b) => a.weather_lead_hours - b.weather_lead_hours).map(item =>
        <tr key={`${item.scenario_id}/${item.weather_lead_hours}`}>
          <th scope="row">{item.weather_lead_hours} ч<br/>{stamp(item.valid_until)}</th>
          <td>{scenarioWeather ? item.scenario_id : item.scenario_id.split("-").at(-1)} / {item.weight}</td>
          <td>{item.air_temp_min_c == null || item.air_temp_max_c == null ? "Данных нет" : `${number.format(item.air_temp_min_c)}…${number.format(item.air_temp_max_c)}`}</td>
          <td>{number.format(item.wind_m_s)} {item.wind_source_ref && <SourceLink source={item.wind_source_ref}/>}</td>
          <td>{item.precip_6h_mean_mm == null ? "Данных нет" : number.format(item.precip_6h_mean_mm)}</td>
          <td>{item.ice_reason ?? "Данных нет"} <SourceLink source={item.source_ref}/></td>
        </tr>)}</tbody>
    </table></div>
  </details>;
}

interface HydroView {
  segment: string;
  segments: string[];
  weather_forecast?: Evidence | null;
  weather_reason: string;
  ice_weather_scenarios?: IceWeatherScenario[];
  waterway_evidence?: WaterwayEvidence[];
  waterway_outcomes?: WaterwayEvidence[];
  discharge_reason: string;
  ice_reason: string;
  ice_advisories: Array<{ same_segment: boolean; report: Evidence }>;
  research: Research | null;
}

function ArchiveAttribution({ source, available }: { source: ArchiveSource; available: boolean }) {
  return <p className="muted">{source.credit}. {source.license}. {available ? "Издание доступно к дате среза" : "Издание появилось после среза"} · <time dateTime={source.available_at}>{stamp(source.available_at)}</time>. <SourceLink source={source.source_ref}/></p>;
}

const cell = (value: number | null) => value === null ? "Нет данных" : number.format(value);

function ResearchResults({ research }: { research: Research }) {
  const { weather, discharge, coverage } = research;
  return <div className="evidence-item">
    <h3>Исследовательский архив</h3>
    <p>ERA5 описывает погоду у бара. Ridge сравнивает прогнозы расхода на отдельном гидропосту. Допуск и загрузку рейса рассчитывают по местным глубинам и осадке с запасом.</p>
    <details className="detail" open>
      <summary>Ridge и инерция · {discharge.location}</summary>
      <p>Пост {discharge.station_code} · {number.format(discharge.days)} значений, из них {number.format(discharge.approved_days)} утверждённых · {date(discharge.first_day)} — {date(discharge.last_day)}.</p>
      <p>Обучение {discharge.train_years.join("–")}, тест {discharge.test_years.join("–")}. Даты и утверждённые наблюдения совпадают. Инерция берёт расход за предыдущий день. Время публикации отдельных значений неизвестно, поэтому проверка предполагает суточную задержку.</p>
      <div className="table-wrap"><table>
        <caption>Средняя абсолютная ошибка расхода, м³/с</caption>
        <thead><tr><th scope="col">Горизонт</th><th scope="col">Ridge</th><th scope="col">Инерция</th><th scope="col">Пар / сезонов</th></tr></thead>
        <tbody>{discharge.benchmark.map(metric => <tr key={metric.horizon_days}>
          <th scope="row">{metric.horizon_days} сут.</th><td>{cell(metric.ridge_mae_m3s)}</td><td>{cell(metric.persistence_mae_m3s)}</td><td>{number.format(metric.test_pairs)} / {metric.test_seasons.length}</td>
        </tr>)}</tbody>
      </table></div>
      {discharge.recent_values.length > 0 && <details className="detail">
        <summary>Последние наблюдения на гидропосту</summary>
        <div className="table-wrap"><table>
          <thead><tr><th scope="col">Дата наблюдения</th><th scope="col">Расход, м³/с</th><th scope="col">Статус</th></tr></thead>
          <tbody>{discharge.recent_values.map(reading => <tr key={reading.day}>
            <th scope="row">{date(reading.day)}</th><td>{cell(reading.value_m3s)}</td><td>{reading.flag === "A" ? "Утверждённое" : "Предварительное"}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
      <ArchiveAttribution source={discharge.source} available={research.discharge_available_at_cutoff}/>
    </details>
    <details className="detail">
      <summary>Погода по реанализу ERA5 · {weather.location}</summary>
      <p>{weather.latitude}° с. ш., {weather.longitude}° в. д. · {number.format(weather.hours)} часов · {date(weather.first_day)} — {date(weather.last_day)}. Показаны до семи завершившихся суток UTC перед срезом.</p>
      {weather.days.length ? <div className="table-wrap"><table>
        <thead><tr><th scope="col">Дата UTC</th><th scope="col">Температура, °C</th><th scope="col">Осадки, мм</th><th scope="col">Ветер, м/с</th><th scope="col">Часов</th></tr></thead>
        <tbody>{weather.days.map(day => <tr key={day.day}>
          <th scope="row">{date(day.day)}</th><td>{cell(day.tavg_c)}</td><td>{cell(day.precip_mm)}</td><td>{cell(day.wind_m_s)}</td><td>{day.hours}</td>
        </tr>)}</tbody>
      </table></div> : <p>В этом окне реанализ отсутствует.</p>}
      <p>В архиве NOAA GHCN-Daily в 2026 году есть наблюдения с {coverage.stations_with_2026} из {coverage.weather_stations} станций. <SourceLink source={coverage.station_source_ref} label="Набор NOAA"/></p>
      <ArchiveAttribution source={weather.source} available={research.weather_available_at_cutoff}/>
    </details>
    <details className="detail">
      <summary>Покрытие наблюдений за льдом</summary>
      <p>{coverage.marine_charts} морских обзорных карт, {coverage.marine_layers} векторных слоёв. Число размеченных сезонов речного льда на выбранном участке — {coverage.labelled_river_ice_seasons}. <SourceLink source={coverage.ice_source_ref} label="Архив ААНИИ"/></p>
    </details>
    <details className="detail"><summary>Идентификатор архива</summary><code>{research.archive_id}</code></details>
  </div>;
}

function useHydroView(url: string, errorMessage: string) {
  const [attempt, setAttempt] = useState(0);
  const [response, setResponse] = useState<{ key: string; data?: HydroView; error?: string }>();
  const key = `${url}/${attempt}`;
  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal }).then(async result => {
      if (!result.ok) throw new Error(errorMessage);
      const data: HydroView = await result.json();
      if (!controller.signal.aborted) setResponse({ key, data });
    }).catch(() => {
      if (!controller.signal.aborted) setResponse({ key, error: errorMessage });
    });
    return () => controller.abort();
  }, [key, url, errorMessage]);
  return {
    response: response?.key === key ? response : undefined,
    lastSegments: response?.data?.segments ?? [],
    retry: () => setAttempt(value => value + 1),
  };
}

function HydroArchivePanel({ url }: { url: string }) {
  const { response, retry } = useHydroView(`${url}&retrospective=true`, "Исследовательский архив недоступен.");
  const view = response?.data;
  return <>
    {!response && <p role="status">Загрузка архива…</p>}
    {response?.error && <p role="status">{response.error} <button type="button" className="small-button" onClick={retry}>Повторить</button></p>}
    {view?.research && <ResearchResults research={view.research}/>}
    {view && !view.research && <p>Архив для этого сценария отсутствует.</p>}
  </>;
}

function HydroOutcomePanel({ url }: { url: string }) {
  const { response, retry } = useHydroView(`${url}&historical=true`, "Поздние гидрометеоданные недоступны.");
  const records = response?.data?.waterway_outcomes ?? [];
  if (!response) return <p role="status">Загрузка поздних свидетельств…</p>;
  if (response.error) return <p role="alert">{response.error} <button type="button" className="small-button" onClick={retry}>Повторить</button></p>;
  return records.length
    ? <WaterwayRecords records={records} title="Свидетельства, опубликованные после среза"/>
    : <p>Для этого среза поздних свидетельств в архиве нет.</p>;
}

function HydroMeteoPanel({ snapshot }: { snapshot: Snapshot }) {
  const [segment, setSegment] = useState("");
  const [retrospective, setRetrospective] = useState(false);
  const [historical, setHistorical] = useState(false);
  const params = new URLSearchParams({ as_of: snapshot.as_of });
  if (segment) params.set("segment", segment);
  if (snapshot.revision) params.set("revision", snapshot.revision);
  if (snapshot.snapshot_id.startsWith("snapshot-")) params.set("snapshot_id", snapshot.snapshot_id);
  const url = `/api/v1/scenarios/${encodeURIComponent(snapshot.scenario_id)}/hydrometeo?${params}`;
  const operating = useHydroView(url, "Не удалось загрузить гидрометеоданные.");
  const view = operating.response?.data;
  const segments = operating.lastSegments;
  const scenarioWeather = view?.weather_forecast?.measure === "Учебное погодное условие";
  return <section className="panel forecast-panel" aria-labelledby="hydrometeo-title">
    <div className="panel-header">
      <div className="panel-title"><div><h2 id="hydrometeo-title">Погода и лёд</h2>{view && <p>{view.segment}</p>}</div></div>
      <button className="small-button" type="button" aria-pressed={historical} onClick={() => setHistorical(!historical)}>{historical ? "Скрыть поздние сведения" : "Показать поздние сведения"}</button>
    </div>
    <div className="panel-body">
      {segments.length > 1 && <label>Участок <select value={segment || segments[0]} onChange={event => setSegment(event.target.value)}>{segments.map(item => <option key={item}>{item}</option>)}</select></label>}
      {!operating.response && <p role="status">Загрузка гидрометеоданных…</p>}
      {operating.response?.error && <p role="status">{operating.response.error} <button type="button" className="small-button" onClick={operating.retry}>Повторить</button></p>}
      {view && <>
        <dl className="hydro-metrics">
          <div><dt>{scenarioWeather ? "Погодное условие" : "Прогноз погоды"}</dt><dd>{view.weather_forecast?.value || "Данных нет"}</dd>
            {view.weather_forecast && <dd>{scenarioWeather ? "Допущение сценария" : "Внешний прогноз"} · доступен с {stamp(view.weather_forecast.known_at)} <SourceLink source={view.weather_forecast.source_ref}/></dd>}
            <dd>{view.weather_reason}</dd>
          </div>
          <div><dt>Сценарии речного льда</dt><dd>{view.ice_reason}</dd></div>
        </dl>
        <IceWeatherScenarios scenarios={view.ice_weather_scenarios ?? []} scenarioWeather={scenarioWeather}/>
        <WaterwayRecords records={view.waterway_evidence ?? []} title="Промеры, путевые извещения и прогнозы"/>
        {view.ice_advisories.length > 0 && <details className="detail"><summary>Доступные ледовые бюллетени</summary>
          {view.ice_advisories.map(({ report, same_segment }) => <article className="evidence-item" key={`${report.segment}/${report.issued_at}`}>
            <h3>{report.segment} · {report.value}</h3>
            <p>{same_segment ? "Выбранный участок" : "Контекст бассейна"} · доступно с <time dateTime={report.known_at}>{stamp(report.known_at)}</time></p>
            <SourceLink source={report.source_ref}/>
          </article>)}
        </details>}
      </>}
      {historical && <HydroOutcomePanel url={url}/>}
      <details className="detail" onToggle={event => setRetrospective(event.currentTarget.open)}>
        <summary>Исследовательский архив расхода</summary>
        {retrospective && <HydroArchivePanel url={url}/>}
      </details>
    </div>
  </section>;
}

export function HydroMeteo({ snapshot }: { snapshot: Snapshot }) {
  return <HydroMeteoPanel key={snapshot.snapshot_id} snapshot={snapshot}/>;
}
