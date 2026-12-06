import { useEffect, useId, useState, type ReactNode } from "react";
import type { Calculation } from "./carrier-api";
import { SourceLink } from "./Forecast";
import { Icon } from "./icons";
import { shortDate, stamp, tonnes } from "./presentation";
import "./seasonal.css";

const episodes = {
  winter: {
    title: "Зимник Усть-Куйга — Казачье",
    subtitle: "Допуск полной массы на участке 0–94 км. Оба среза используют одинаковые партии, автомобиль, ставки и календарь.",
    cutoffs: [
      { label: "2 декабря", at: "2026-12-02T00:00:00Z" },
      { label: "5 декабря", at: "2026-12-05T00:00:00Z" },
    ],
    scope: (item: SeasonalRecord) => item.section_id === "ust-kuiga-kazachye-km-0-94",
  },
  autumn: {
    title: "Осеннее ледообразование на Индигирке",
    subtitle: "Белая Гора — Чокурдах. Прогноз задаёт окно явления. В расчёте для рейса срабатывает правило допуска судна.",
    cutoffs: [
      { label: "24 сентября", at: "2026-09-24T00:00:00Z" },
      { label: "25 сентября", at: "2026-09-25T00:00:00Z" },
    ],
    scope: (item: SeasonalRecord) => item.section_id === "belaya-gora-chokurdakh" && item.measure === "stable_ice_onset",
  },
  air: {
    title: "Авиационный резерв · Северный — Усть-Куйга",
    subtitle: "Учебный рейс с отдельным подтверждением борта и площадок. Фактическая октябрьская поставка 11 т относится к другим рейсам.",
    cutoffs: [
      { label: "До подтверждения", at: "2026-09-23T23:59:59Z" },
      { label: "Подтверждение доступно", at: "2026-09-24T00:00:00Z" },
    ],
    scope: (item: SeasonalRecord) => item.section_id === "severny-ust-kuiga-training-air" && item.measure === "air_dispatch_confirmation",
  },
  spring: {
    title: "Весеннее вскрытие Яны",
    subtitle: "Юбилейное (Казачье). Оба сообщения относятся к посту. Для движения нужен отдельный допуск по всему участку.",
    cutoffs: [
      { label: "29 мая", at: "2026-05-29T00:00:00Z" },
      { label: "30 мая", at: "2026-05-30T00:00:00Z" },
    ],
    scope: (item: SeasonalRecord) => item.section_id === "yana-yubileynoye" && item.measure === "spring_breakup",
  },
};

type Episode = keyof typeof episodes;
export interface SeasonalView { episode: Episode; asOf: string }

export function readSeasonalView(query: URLSearchParams): SeasonalView {
  const requested = query.get("episode");
  const episode = requested && Object.hasOwn(episodes, requested) ? requested as Episode : "winter";
  const date = query.get("seasonal_as_of") ?? query.get("as_of");
  const cutoffs = episodes[episode].cutoffs;
  return { episode, asOf: cutoffs.find(item => Date.parse(item.at) === Date.parse(date ?? ""))?.at ?? cutoffs[0].at };
}

export function setSeasonalQuery(query: URLSearchParams, view: SeasonalView) {
  // The dispatch snapshot has its own as_of, including when a decision is pinned.
  query.set("episode", view.episode);
  query.set("seasonal_as_of", view.asOf);
}

export function seasonalEpisode(scenario: string): Exclude<Episode, "spring"> | undefined {
  if (scenario.startsWith("winter-yana-v1")) return "winter";
  if (scenario.startsWith("october-indigirka-")) return "autumn";
  if (scenario.startsWith("september-yana-air-v1")) return "air";
}

interface SeasonalRecord {
  record_id: string;
  release_id: string;
  source_url: string;
  document_url?: string | null;
  document_date?: string | null;
  publication_as_listed?: string | null;
  availability_basis: string;
  known_at: string;
  sha256?: string | null;
  artifact_kind?: string | null;
  retrieved_at?: string | null;
  license?: string | null;
  kind: "observation" | "forecast" | "historical_outcome" | "notice";
  segment: string;
  section_id: string;
  validity: { start: string; end: string | null };
  validity_end_known: boolean;
  measure: string;
  value: number | string | null;
  unit: string;
  restriction: string;
  authority?: string | null;
  state?: "open" | "closed" | "ambiguous" | "planned" | null;
  coverage?: {
    road_name?: string;
    boundaries?: { source: string; start_m: number; end_m: number }[];
  };
}

const measures: Record<string, string> = {
  road_gross_mass_limit_kg: "Допуск полной массы",
  road_closure: "Закрытие участка",
  road_schedule: "Примерный график",
  air_dispatch_confirmation: "Подтверждение вылета",
  first_floating_ice: "Первые плавучие формы",
  stable_ice_onset: "Начало устойчивого ледообразования",
  freezeup: "Установление ледостава",
  spring_breakup: "Весеннее вскрытие",
};

const evidenceAuthority: Record<string, number> = { binding_order: 2, status_summary: 1 };

const artifactLabels: Record<string, string> = {
  original_signed_pdf: "Оригинал подписанного PDF",
  verified_structured_extract: "Проверенное структурированное извлечение",
  derived_csv: "Производная таблица",
  synthetic_fixture: "Документ учебного сценария",
};

const boundarySources: Record<string, string> = { signed_order_pdf: "Подписанный приказ", news_page: "Новость" };

function kms(meters: number) {
  return `${Math.floor(meters / 1000)}+${String(meters % 1000).padStart(3, "0")}`;
}

function recordText(item: SeasonalRecord) {
  if (item.state === "ambiguous") return "Режим требует подтверждения";
  if (item.state === "closed") return "Участок закрыт";
  if (item.measure === "road_gross_mass_limit_kg" && typeof item.value === "number") return tonnes(item.value);
  if (item.value != null) return String(item.value);
  return measures[item.measure] ?? "Сведения об участке";
}

function RecordDetails({ item }: { item: SeasonalRecord }) {
  return <article className="evidence-item">
    <div><span className={`badge ${item.kind === "forecast" ? "blue" : "neutral"}`}>
      {item.authority === "scenario_confirmation" ? "Допущение сценария" : item.kind === "forecast" ? "Внешний прогноз" : "Наблюдение источника"}
    </span><h3>{measures[item.measure] ?? item.segment} · {recordText(item)}</h3></div>
    <p>{item.segment}{item.coverage?.road_name && ` · ${item.coverage.road_name}`}</p>
    <p>{item.restriction}</p>
    {item.coverage?.boundaries?.length ? <ul>
      {item.coverage.boundaries.map((scope, index) => <li key={index}>{boundarySources[scope.source] ?? scope.source} · км {kms(scope.start_m)}–{kms(scope.end_m)}</li>)}
    </ul> : null}
    <dl className="evidence-meta">
      <div><dt>Выпуск</dt><dd>{item.release_id}</dd></div>
      {item.document_date && <div><dt>Дата документа</dt><dd>{shortDate(item.document_date)}</dd></div>}
      {item.publication_as_listed && <div><dt>Отметка публикации</dt><dd>{item.publication_as_listed.replace("T", " ")}</dd></div>}
      <div><dt>Доступно с</dt><dd><time dateTime={item.known_at}>{stamp(item.known_at)}</time></dd></div>
      {item.measure.startsWith("road_") && <div><dt>Действие документа</dt><dd>{stamp(item.validity.start)}{item.validity.end ? ` — ${stamp(item.validity.end)}` : " · окончание не указано"}</dd></div>}
    </dl>
    <p className="muted">{item.availability_basis}</p>
    <div className="carrier-replan-links">
      <SourceLink source={item.source_url}/>
      {item.document_url && item.document_url !== item.source_url && <SourceLink source={item.document_url} label="Документ"/>}
    </div>
    {item.sha256 && <details className="detail">
      <summary>Версия источника</summary>
      {item.artifact_kind && <p>{artifactLabels[item.artifact_kind] ?? "Версия публикации"}</p>}
      {item.retrieved_at && <p>Получено для архива {/^\d{4}-\d{2}-\d{2}$/.test(item.retrieved_at) ? shortDate(item.retrieved_at) : stamp(item.retrieved_at)}</p>}
      <p>{item.license}</p><p className="seasonal-hash">{item.sha256}</p>
    </details>}
  </article>;
}

function IceWindows({ records }: { records: SeasonalRecord[] }) {
  const ranges = records.map(item => ({
    item,
    start: Date.parse(item.validity.start),
    end: item.validity.end ? Date.parse(item.validity.end) : Number.NaN,
  })).filter(range => range.end > range.start);
  if (!ranges.length) return null;
  const start = Math.min(...ranges.map(range => range.start));
  const span = Math.max(...ranges.map(range => range.end)) - start;
  return <div className="seasonal-windows" role="group" aria-label="Окна явления по выпускам">
    {ranges.map(({ item, start: from, end: to }) => <div className="seasonal-window" key={item.record_id}>
      <span>{item.document_date ? shortDate(item.document_date) : shortDate(item.known_at)} · {recordText(item)}</span>
      <span className="seasonal-window-track" aria-hidden="true">
        <i style={{ left: `${100 * (from - start) / span}%`, width: `${100 * (to - from) / span}%` }}/>
      </span>
    </div>)}
  </div>;
}

function AutumnRule({ scenarioId, calculation, notice }: {
  scenarioId: string; calculation?: Calculation; notice: SeasonalRecord;
}) {
  const regular = calculation?.trips.find(trip => trip.path_id === "october-regular");
  const restriction = regular?.leg_limits?.find(limit => limit.limit_kind === "ice");
  const shifted = scenarioId.startsWith("october-indigirka-shift-v1");
  // The v1 experiment moves the published interval two calendar days forward.
  // The source uses local inclusive dates, while validity.end is exclusive.
  const localDay = (time: string, offset: number) => new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Asia/Srednekolymsk", day: "2-digit", month: "2-digit",
  }).format(Date.parse(time) + offset * 86400000);
  return <div className="seasonal-rule">
    <p><strong>Официальное окно МЧС · {recordText(notice)}</strong></p>
    {shifted && notice.validity.end && <p><strong>Учебный сдвиг +2 суток · {localDay(notice.validity.start, 2)}–{localDay(notice.validity.end, 1)}</strong></p>}
    <p>Учебное судно без ледового допуска не может пересекать расчётное окно.
      {regular && (restriction?.status === "unknown" ? " Для проверки позднего рейса недостаточно данных."
        : restriction?.max_kg === 0 ? " Поздний рейс пересекает окно и исключён."
        : regular.status === "feasible" && (regular.max_kg ?? 0) > 0 ? " Поздний рейс проходит до начала окна." : "")}</p>
  </div>;
}

export function SeasonalEvidence({ episode, asOf, snapshotId, token, overview, scenarioId, calculation }: {
  scenarioId?: string; calculation?: Calculation;
  episode: Episode; asOf: string; snapshotId?: string; token?: string; overview?: ReactNode;
}) {
  const titleId = useId();
  const [attempt, setAttempt] = useState(0);
  const [response, setResponse] = useState<{ key: string; records?: SeasonalRecord[]; error?: string }>();
  const key = `${asOf}/${snapshotId ?? ""}`;
  useEffect(() => {
    if (snapshotId && !token) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ as_of: asOf });
    const path = snapshotId ? `/carrier/snapshots/${encodeURIComponent(snapshotId)}/seasonal-evidence` : "/seasonal-evidence";
    fetch(`/api/v1${path}?${query}`, {
      signal: controller.signal,
      cache: "no-store",
      headers: snapshotId ? { Authorization: `Bearer ${token}` } : undefined,
    }).then(result => {
      if (result.status === 409) throw new Error("Срез в ссылке расходится с закреплёнными свидетельствами.");
      if (!result.ok) throw new Error("Свидетельства недоступны.");
      return result.json();
    }).then(data => {
      if (!controller.signal.aborted) setResponse({ key, records: data.records });
    }).catch(error => {
      if (!controller.signal.aborted) setResponse({ key, error: error instanceof Error ? error.message : "Свидетельства недоступны." });
    });
    return () => controller.abort();
  }, [asOf, attempt, key, snapshotId, token]);

  const selected = response?.key === key ? response : undefined;
  const records = selected?.records?.filter(episodes[episode].scope).sort((a, b) =>
    Date.parse(b.known_at) - Date.parse(a.known_at)
    || (evidenceAuthority[b.authority ?? ""] ?? 0) - (evidenceAuthority[a.authority ?? ""] ?? 0)) ?? [];
  const latest = records[0];
  const ice = episode === "autumn" || episode === "spring";
  const related = episode === "winter" ? selected?.records?.filter(item => item.measure.startsWith("road_") && !episodes.winter.scope(item)) ?? [] : [];
  return <section className="panel carrier-replan-card seasonal-evidence" aria-labelledby={titleId}>
    <div className="carrier-replan-card-head">
      <div><h2 id={titleId}>{episode === "winter" ? "Что изменилось на зимнике" : episode === "air" ? "Подтверждение авиационного резерва" : "Ледовые свидетельства"}</h2><p className="carrier-replan-context">Данные к {stamp(asOf)}</p></div>
      {latest && <span className={`badge ${latest.state === "closed" ? "red" : latest.state === "ambiguous" || latest.state === "planned" ? "amber" : "blue"}`}>{measures[latest.measure]}</span>}
    </div>
    {snapshotId && !token ? <p>Откройте сохранённую запись с ключом, чтобы увидеть закреплённые свидетельства.</p>
      : !selected ? <p role="status">Загрузка свидетельств…</p>
      : !selected.records ? <p role="alert">{selected.error} <button type="button" className="small-button" onClick={() => {
        setResponse(undefined); setAttempt(value => value + 1);
      }}>Повторить</button></p>
      : !latest ? <p role="status">Данных нет. К выбранному срезу выпуск ещё недоступен.</p>
      : <>
        <strong className="seasonal-value">{recordText(latest)}{episode === "winter" && latest.state === "open" && <small> полной массы</small>}</strong>
        <p>{latest.segment} · {latest.release_id} · доступно с <time dateTime={latest.known_at}>{stamp(latest.known_at)}</time></p>
        {episode === "spring" && <>
          <span className="badge amber">Недостаточно данных для прохода по маршруту</span>
        </>}
        {episode === "winter" && latest.authority === "binding_order" && latest.state === "open" && <p>
          Приказ подтверждает только предел полной массы на этом участке с {stamp(latest.validity.start)}
          {latest.validity.end ? " до " + stamp(latest.validity.end) : " (окончание не указано)"}.
          Полезную нагрузку рассчитываем по массе и осевым ограничениям учебного автомобиля.
        </p>}
        {episode === "autumn" && scenarioId && <AutumnRule scenarioId={scenarioId} calculation={calculation} notice={latest}/>}
        {overview}
        <p>{latest.restriction}</p>
        {ice && <IceWindows records={records}/>}
        <details className="carrier-replan-disclosure">
          <summary>{records.length > 1 ? `Выпуски и источники · ${records.length}` : "Выпуск и источник"}</summary>
          {records.map(item => <RecordDetails key={item.record_id} item={item}/>)}
        </details>
      </>}
    {related.length > 0 && <details className="carrier-replan-disclosure">
      <summary>Смежные участки и ограничения</summary>
      {related.map(item => <RecordDetails key={item.record_id} item={item}/>)}
    </details>}
  </section>;
}

export function SeasonalCutoffs({ episode, asOf, onCutoff }: { episode: Episode; asOf: string; onCutoff: (at: string) => void }) {
  return <div className="segmented seasonal-controls" role="group" aria-label="Демонстрационные срезы">{episodes[episode].cutoffs.map(cutoff =>
    <button type="button" key={cutoff.at} aria-pressed={Date.parse(asOf) === Date.parse(cutoff.at)} onClick={() => onCutoff(cutoff.at)}>{cutoff.label}</button>)}</div>;
}

function scenarioLink(scenario: string, asOf: string, section = "carrier") {
  return `?${new URLSearchParams({ scenario, section, as_of: asOf })}`;
}

export function SeasonalCatalog({ view, onChange }: { view: SeasonalView; onChange: (view: SeasonalView) => void }) {
  const { episode, asOf } = view;
  const active = episodes[episode];
  return <section className="carrier-replan" aria-labelledby="seasonal-title">
    <header className="carrier-replan-head">
      <h1 id="seasonal-title" tabIndex={-1}>Сезонные сценарии</h1>
      <a className="small-button" href={scenarioLink("yana-food-v2", "2026-09-22T00:00:00Z", "forecast")}>К прогнозу воды <Icon name="right" size={14}/></a>
    </header>
    <div className="segmented seasonal-controls" role="group" aria-label="Сценарий">
      {([[ "winter", "Зимник" ], [ "autumn", "Осенний лёд" ], [ "spring", "Весенний ледоход" ], [ "air", "Авиационный резерв" ]] as const).map(([id, label]) =>
        <button type="button" key={id} aria-pressed={episode === id} onClick={() => onChange({ episode: id, asOf: episodes[id].cutoffs[0].at })}>{label}</button>)}
    </div>
    <section className="panel carrier-replan-card seasonal-intro">
      <div><h2>{active.title}</h2><p>{active.subtitle}</p></div>
      <SeasonalCutoffs episode={episode} asOf={asOf} onCutoff={at => onChange({ episode, asOf: at })}/>
      {episode !== "spring" && <div className="carrier-replan-links">
        <a className="button primary" href={episode === "winter" ? scenarioLink("winter-yana-v1", asOf) : episode === "air" ? scenarioLink("september-yana-air-v1", asOf) : scenarioLink("october-indigirka-v1", "2026-10-03T00:00:00Z")}>Открыть расчёт рейса <Icon name="arrow" size={16}/></a>
        {episode === "autumn" && <a className="small-button" href={scenarioLink("october-indigirka-shift-v1", "2026-10-03T00:00:00Z")}>Расчёт со сдвигом окна</a>}
      </div>}
    </section>
    <SeasonalEvidence episode={episode} asOf={asOf}/>
  </section>;
}
