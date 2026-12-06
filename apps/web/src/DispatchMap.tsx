import { useEffect, useRef, useState } from "react";
import { ChevronRight, List, MapPin, Search, ShieldAlert, Waves, X } from "lucide-react";
import { AtlasCanvas, AtlasSources, locateOnRiver, overviewReach, type AtlasReach } from "./BasinMap";
import { basinData, type BasinData, type Position } from "./basin-data";
import waterways from "./regional-rivers.json";
import winterRoad from "./winter-road.json";
import { hydrologicalSampleTime, hydrologicalStations } from "./hydrological-stations";
import type { Action } from "./contracts";
import { date, modeLabel, nodeLabel, number, stamp, time, tonnes } from "./presentation";

// Relief extent and generalized Natural Earth rivers from Severny-Alliance-React.
// Source links and the individual GeoNames IDs are available in AtlasSources.
const basins = Object.values(basinData).filter((data): data is BasinData => !!data);
const rivers = waterways.rivers as Record<(typeof hydrologicalStations)[number]["river"], Position[][]>;
const region: BasinData = {
  lines: Object.values(rivers).flat(),
  context: [...basins.flatMap(data => data.context), ...waterways.context as BasinData["context"]],
  places: [
    ...basins.flatMap(data => data.places),
    { id: "2027044", label: "Батагай", position: [134.6351, 67.6549] },
    { id: "deputatsky", label: "Депутатский", position: [139.9811, 69.3108] },
  ],
};
const stationsOnRiver = hydrologicalStations.map(station => ({
  ...station, ...locateOnRiver(rivers[station.river], station.position),
}));

const normalize = (text: string) => text.trim().toLocaleLowerCase("ru").replaceAll("ё", "е");
const name = (action: Action) => action.origin === action.destination
  ? nodeLabel(action.origin) : nodeLabel(action.origin) + " → " + nodeLabel(action.destination);

type Reach = AtlasReach & { action: Action; schematic: boolean };
type MapItem = { id: string; label: string; type: string; position: Position; keywords?: string };

const mapNode = (id: string) => id.replace("kuiga", "kuyga");

function winterTrace(action: Action) {
  if (action.mode !== "road") return;
  const [from, to] = [mapNode(action.origin), mapNode(action.destination)];
  const trace = winterRoad.coordinates as Position[];
  if (from === "ust-kuyga" && to === "kazachye") return trace;
  if (from === "kazachye" && to === "ust-kuyga") return [...trace].reverse();
}

function pathGeometry(action: Action): Position[] | undefined {
  const start = region.places.find(place => place.node === mapNode(action.origin));
  const finish = region.places.find(place => place.node === mapNode(action.destination));
  if (!start || !finish || start === finish) return;
  if (action.mode === "river") return overviewReach(region, start, finish);
  if (action.mode === "road") return winterTrace(action);
  const [x, y] = start.position;
  const [endX, endY] = finish.position;
  return [start.position, [(x + endX) / 2, (y + endY) / 2], finish.position];
}

function MapSearch({ items, pick }: { items: MapItem[]; pick: (item: MapItem) => void }) {
  const [query, setQuery] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const key = normalize(query);
  const matches = key ? items.filter(item => normalize([item.label, item.type, item.keywords].join(" ")).includes(key)).slice(0, 6) : [];
  function clear() {
    setQuery("");
    field.current?.focus({ preventScroll: true });
  }
  function choose(item: MapItem) {
    pick(item);
    clear();
  }
  return <form className="atlas-search" role="search" aria-label="Поиск на карте" onSubmit={event => {
    event.preventDefault();
    if (matches.length) choose(matches[0]);
  }} onKeyDown={event => {
    if (event.key === "Escape" && query) {
      event.preventDefault();
      event.stopPropagation();
      clear();
    }
  }}>
    <div className="atlas-search-field">
      <MapPin size={18} aria-hidden/>
      <input ref={field} value={query} onChange={event => setQuery(event.target.value)}
        aria-label="Найти пункт, участок или гидропост" placeholder="Пункт, участок или гидропост"/>
      {query && <button type="button" className="atlas-search-clear" onClick={clear} aria-label="Очистить поиск"><X size={16}/></button>}
      <button type="submit" aria-label="Найти на карте"><Search size={18}/></button>
    </div>
    {key && (matches.length ? <div className="atlas-search-results">{matches.map(item =>
      <button key={item.id} type="button" onClick={() => choose(item)}><span>{item.label}</span><small>{item.type}</small></button>
    )}</div> : <p role="status" className="atlas-search-empty">Совпадений нет. Попробуйте другое название.</p>)}
  </form>;
}

export function DispatchMap({ basin, actions, risk, alternative, preview, title, onRisk, onPick, detail }: {
  basin: string; actions: Action[]; risk?: { segment: string; label: string; detail: string; kg: number | null }; alternative: boolean; preview: boolean;
  title?: string; onRisk: () => void; onPick: () => void; detail?: string;
}) {
  const [focused, setFocused] = useState(preview);
  const [selected, setSelected] = useState<string>();
  const extras = useRef<HTMLDetailsElement>(null);
  const legend = useRef<HTMLDetailsElement>(null);
  const riskSegment = risk?.segment;
  const legs = actions.map((action, index) => ({ action, id: "leg:" + index, coordinates: pathGeometry(action) }));
  const reaches: Reach[] = legs.flatMap(({ action, id, coordinates }) => coordinates ? [{
    id, action, label: name(action), nodes: [mapNode(action.origin), mapNode(action.destination)], coordinates,
    layer: alternative ? "alternative" : "baseline", risk: riskSegment === action.segment,
    mode: action.mode, schematic: action.mode !== "river" && action.mode !== "road",
  }] : []);
  // An unnamed berth has no coordinates. Draw the known river corridor only.
  if (!reaches.length && actions.length > 1 && actions.every(item => item.mode === "river")) {
    const first = actions[0];
    const last = actions[actions.length - 1];
    const corridor = { ...first, destination: last.destination, end: last.end };
    const coordinates = pathGeometry(corridor);
    if (coordinates) reaches.push({
      id: "corridor", action: corridor, label: name(corridor), coordinates,
      nodes: [mapNode(first.origin), mapNode(last.destination)],
      layer: alternative ? "alternative" : "baseline", mode: "river", schematic: false,
    });
  }
  const items: MapItem[] = [
    ...region.places.map(place => ({ id: "place:" + place.id, label: place.label, position: place.position, type: "Пункт" })),
    ...stationsOnRiver.map(station => ({ ...station, type: `Гидропост · ${station.river}` })),
    ...reaches.map(reach => ({ id: reach.id, label: name(reach.action), type: reach.risk ? "Участок риска" : "Участок рейса",
      position: reach.coordinates[Math.floor(reach.coordinates.length / 2)], keywords: reach.action.segment })),
  ];
  const place = region.places.find(item => "place:" + item.id === selected);
  const station = hydrologicalStations.find(item => item.id === selected);
  const leg = legs.find(item => item.id === selected);
  const corridor = selected === "corridor" && reaches.find(item => item.id === selected);
  const scope = focused && reaches.length > 0;
  const route = actions.length ? nodeLabel(actions[0].origin) + " → " + nodeLabel(actions.at(-1)!.destination) : undefined;
  const road = reaches.some(item => item.mode === "road");
  const schematic = reaches.some(item => item.schematic);
  const incomplete = legs.some(leg => leg.action.origin !== leg.action.destination && !leg.coordinates);
  function inspect(id: string) {
    if (extras.current) extras.current.open = false;
    if (legend.current) legend.current.open = false;
    setSelected(id);
    onPick();
  }
  useEffect(() => {
    function close(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open]")) return;
      if (extras.current?.open) extras.current.open = false;
      else if (legend.current?.open) legend.current.open = false;
      else setSelected(undefined);
    }
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, []);
  return <div className="voyage-map-block voyage-map-original">
    <section className="panel route-panel route-panel--canvas" aria-label="Карта поставки">
      <div className="panel-header">
        <div className="panel-title"><div>
          <h1>{road ? "Зимник" : scope ? (alternative ? "Маршрут варианта" : "Маршрут рейса") : "Яна и Индигирка"}</h1>
          <p>{route ?? "Маршрут для выбора не задан"}{incomplete ? " · часть пути без координат" : schematic ? " · схема" : ""}</p>
          {alternative && title && <p>{title}</p>}
        </div></div>
        <div className="segmented" role="group" aria-label="Вид карты">
          <button type="button" disabled={!reaches.length} aria-pressed={scope} onClick={() => { setFocused(true); setSelected(undefined); }}>Рейс</button>
          <button type="button" aria-pressed={!scope} onClick={() => { setFocused(false); setSelected(undefined); }}>Обе реки</button>
        </div>
        {risk && <button type="button" className="atlas-risk-summary" onClick={onRisk} title={risk.detail}>
          <ShieldAlert size={16} aria-hidden/><span>{risk.label}{risk.kg ? " · " + tonnes(risk.kg) + " под риском" : ""}</span><ChevronRight size={16} aria-hidden/>
        </button>}
      </div>
      <figure className="atlas-figure">
        <AtlasCanvas key={String(scope)} data={region} dashboard basin={basin} route={scope}
          reaches={reaches} stations={stationsOnRiver} selected={selected} onSelect={inspect}
          search={focus => <MapSearch items={items} pick={item => { focus(item.position, item.id.startsWith("hydro:")); inspect(item.id); }}/>}/>
        {road && <a className="atlas-attribution" href={winterRoad.url} target="_blank" rel="noreferrer">{winterRoad.source}</a>}
        <details ref={legend} className="atlas-map-meta" data-map-utility="">
          <summary title="Легенда и источники"><List size={15}/><span className="atlas-utility-label">Легенда и источники</span></summary>
          <div className="atlas-map-meta-content">
            <div className="atlas-legend">
              <span><i className="atlas-key atlas-key--river"/>Обобщённое русло</span>
              <span><i className={road ? "atlas-key atlas-key--road" : alternative ? "atlas-key atlas-key--alternative" : "atlas-key atlas-key--baseline"}/>{alternative ? "Предпросмотр" : "Исходный рейс"}</span>
              {riskSegment && <span><i className="atlas-key atlas-key--risk"/>Участок риска</span>}
              <span><i className="atlas-key atlas-key--place"/>Населённый пункт</span>
              <span><Waves size={16} className="atlas-hydro-key" aria-hidden/>Гидропост</span>
            </div>
            {road && <p>Обзорная трасса зимника с подъездами по <a href="https://www.openstreetmap.org/way/462042762" target="_blank" rel="noreferrer">OpenStreetMap</a> ({winterRoad.license}). Длина и допуск берутся из документов по дороге.</p>}
            {!road && <p>{schematic ? "Линия соединяет пункты по прямой. Геометрия трассы отсутствует." : "Положение на русле показано обзорно по ближайшим точкам."}</p>}
            <AtlasSources data={region} coordinates/>
          </div>
        </details>
      </figure>
      <div className="atlas-details" aria-live="polite">
        {(place || station || leg || corridor) && <div className="atlas-inspector-frame">
          <button type="button" className="atlas-close" aria-label="Закрыть объект" onClick={() => setSelected(undefined)}><X size={18}/></button>
          <div className="atlas-inspector">
            {place && <>
              <span className="atlas-inspector-label">Населённый пункт</span><h3>{place.label}</h3>
              <p>{place.position[1].toFixed(3)}° с. ш., {place.position[0].toFixed(3)}° в. д.</p>
              {actions.some(action => mapNode(action.origin) === place.node || mapNode(action.destination) === place.node)
                ? legs.filter(({ action }) => mapNode(action.origin) === place.node || mapNode(action.destination) === place.node).map(({ action, id }) =>
                  <button type="button" key={id} className="small-button" onClick={() => inspect(id)}>{name(action)} · {stamp(action.start)}</button>)
                : <p>У выбранной поставки здесь нет операций.</p>}
            </>}
            {station && <div className="atlas-hydro-details">
              <span className="atlas-inspector-label">Гидропост · {station.river}</span><h3>{station.label}</h3>
              <dl>
                <div className="atlas-hydro-level">
                  <dt>Уровень воды</dt>
                  <dd>{number.format(station.level)} <small>см</small></dd>
                </div>
                <div className="atlas-hydro-change">
                  <dt>Изменение за сутки</dt>
                  <dd>{station.change > 0 ? "+" : station.change < 0 ? "−" : ""}{number.format(Math.abs(station.change))} см</dd>
                </div>
              </dl>
              <p>Учебные данные · <time dateTime={hydrologicalSampleTime}>{date(hydrologicalSampleTime)}, {time(hydrologicalSampleTime)} UTC</time></p>
            </div>}
            {corridor && <>
              <span className="atlas-inspector-label">Речной коридор · {title}</span>
              <h3>{name(corridor.action)}</h3>
              <p>Координаты причала перевалки отсутствуют. Показано русло между известными пунктами.</p>
              {detail && <p>{detail}</p>}
              {legs.map(({ id, action }) => <button type="button" className="small-button" key={id} onClick={() => inspect(id)}>
                {name(action)} · {stamp(action.start)}
              </button>)}
            </>}
            {leg && <>
              <span className="atlas-inspector-label">{modeLabel[leg.action.mode]} · {title}</span><h3>{name(leg.action)}</h3>
              <p>{leg.action.segment}</p><p>{stamp(leg.action.start)} → {stamp(leg.action.end)}</p>
              {detail && <p>{detail}</p>}
              {risk && leg.action.segment === riskSegment && <p className="atlas-risk-detail">{risk.detail}</p>}
              {leg.coordinates && leg.action.mode === "road" && <p>Зимник с подъездами по OpenStreetMap. Линия показана обзорно.</p>}
              {(!leg.coordinates || (leg.action.mode !== "river" && leg.action.mode !== "road")) && <p>Точная привязка плеча к местности отсутствует.</p>}
              <button type="button" className="atlas-risk-button" onClick={onRisk}>Условия и ограничения</button>
            </>}
          </div>
        </div>}
      </div>
      <details ref={extras} className="atlas-map-extras">
        <summary title="Объекты на карте"><MapPin size={15}/><span className="atlas-utility-label">Объекты на карте</span></summary>
        <div className="atlas-segment-controls" role="group" aria-label="Участки на карте">
          {legs.map(({ action, id }) => <button key={id} type="button" aria-pressed={selected === id} onClick={() => inspect(id)}
            className={riskSegment === action.segment ? "atlas-risk-segment" : ""}>
            {riskSegment === action.segment && "Риск · "}{name(action)}</button>)}
        </div>
        <details className="atlas-object-list"><summary>Населённые пункты на карте</summary>
          <ul>{region.places.map(item => <li key={item.id}><button className="small-button" onClick={() => inspect("place:" + item.id)}>{item.label}</button></li>)}</ul>
        </details>
        <details className="atlas-object-list"><summary>Гидропосты</summary>
          <ul>{hydrologicalStations.map(item => <li key={item.id}>
            <button type="button" className="small-button" aria-pressed={selected === item.id} onClick={() => inspect(item.id)}>
              {item.river} · {item.label}
            </button>
          </li>)}</ul>
        </details>
      </details>
    </section>
  </div>;
}
