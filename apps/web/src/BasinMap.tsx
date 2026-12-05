import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { basinData, type BasinData, type BasinPlace, type Position } from "./basin-data";
import { Icon } from "./icons";

const kmPerDegree = 111.195;
const coordinateFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
const zoomLevels = [1, 1.4, 2, 2.8, 4];

export type AtlasReach = {
  id: string;
  nodes: [origin: string, destination: string];
  coordinates: Position[];
  layer: "baseline" | "alternative";
  risk?: boolean;
};

function bounds(points: Position[]) {
  const x = points.map(([longitude]) => longitude);
  const y = points.map(([, latitude]) => latitude);
  return [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)];
}

function fitProjection(points: Position[], width: number, height: number) {
  const [west, south, east, north] = bounds(points);
  const longitude = (west + east) / 2;
  const latitude = (north + south) / 2;
  const longitudeKm = kmPerDegree * Math.cos(latitude * Math.PI / 180);
  const scale = Math.min(
    (width - Math.min(width * .36, 200)) / Math.max((east - west) * longitudeKm, 1),
    (height - 110) / Math.max((north - south) * kmPerDegree, 1),
  );

  return { longitude, latitude, longitudeKm, scale };
}

function nearestOnLine(line: Position[], place: Position, longitudeFactor: number) {
  let nearest = { index: 0, distance: Infinity, point: line[0], step: 0 };

  for (let index = 0; index < line.length - 1; index++) {
    const start = line[index];
    const end = line[index + 1];
    const dx = (end[0] - start[0]) * longitudeFactor;
    const dy = end[1] - start[1];
    const length = dx * dx + dy * dy;
    const step = length ? Math.max(0, Math.min(1, ((place[0] - start[0]) * longitudeFactor * dx + (place[1] - start[1]) * dy) / length)) : 0;
    const point: Position = [start[0] + (end[0] - start[0]) * step, start[1] + dy * step];
    const distance = Math.hypot((place[0] - point[0]) * longitudeFactor, place[1] - point[1]) * kmPerDegree;
    if (distance < nearest.distance) nearest = { index, distance, point, step };
  }

  return nearest;
}

export function overviewReach(data: BasinData, origin: BasinPlace, destination: BasinPlace): Position[] | undefined {
  const longitudeFactor = Math.cos((origin.position[1] + destination.position[1]) * Math.PI / 360);
  const candidates = data.lines.map(line => ({
    line,
    from: nearestOnLine(line, origin.position, longitudeFactor),
    to: nearestOnLine(line, destination.position, longitudeFactor),
  }));
  const best = candidates
    .filter(({ from, to }) => Math.max(from.distance, to.distance) <= 10)
    .sort((a, b) => a.from.distance + a.to.distance - b.from.distance - b.to.distance)[0];
  if (!best) return undefined;

  const { line, from, to } = best;
  const reverse = from.index + from.step > to.index + to.step;
  const start = reverse ? to : from;
  const end = reverse ? from : to;
  const path = [start.point, ...line.slice(start.index + 1, end.index + 1), end.point];
  return reverse ? path.reverse() : path;
}

const formatCoordinate = (value: number, suffix: string) => `${coordinateFormat.format(value)}° ${suffix}`;

function scaleDistance(km: number) {
  const order = 10 ** Math.floor(Math.log10(km));
  return order * ([5, 2, 1].find(step => step * order <= km) ?? 1);
}

function gridValues(min: number, max: number, interval: number) {
  return Array.from({ length: Math.max(0, Math.floor(max / interval) - Math.ceil(min / interval) + 1) },
    (_, index) => (Math.ceil(min / interval) + index) * interval);
}

export function AtlasCanvas({ basin, data, reaches = [], selected, onSelect, route = false }: {
  basin: string;
  data: BasinData;
  reaches?: AtlasReach[];
  selected?: string;
  onSelect?: (id: string) => void;
  route?: boolean;
}) {
  const instructions = useId();
  const element = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; x: number; y: number; origin: Position; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const [{ width, height }, setSize] = useState({ width: 640, height: 360 });
  const [zoomIndex, setZoom] = useState(0);
  const [pan, setPan] = useState<Position>([0, 0]);
  const [dragging, setDragging] = useState(false);

  useLayoutEffect(() => {
    const viewport = element.current;
    if (!viewport) return;
    const resize = () => setSize({ width: Math.max(viewport.clientWidth, 200), height: viewport.clientHeight });
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(viewport);
    return () => observer.disconnect();
  }, []);

  const routeNodes = new Set(reaches.flatMap(reach => reach.nodes));
  const anchors = data.places.filter(place => place.node && routeNodes.has(place.node));
  const fit = route && reaches.length
    ? [...reaches.flatMap(reach => reach.coordinates), ...anchors.map(place => place.position)]
    : [...data.lines.flat(), ...data.places.map(place => place.position)];
  const { longitude, latitude, longitudeKm, scale: baseScale } = fitProjection(fit, width, height);
  const scale = baseScale * zoomLevels[zoomIndex];
  const centerX = width / 2 + pan[0] * width;
  const centerY = height / 2 + pan[1] * height;
  const project = ([lon, lat]: Position): Position => [
    centerX + (lon - longitude) * longitudeKm * scale,
    centerY - (lat - latitude) * kmPerDegree * scale,
  ];
  const coordinates = (points: Position[]) => points.map(point => project(point).map(value => value.toFixed(1)).join(",")).join(" ");
  const scaleKm = scaleDistance(Math.min(width * .22, 107) / scale);
  const scaleWidth = scaleKm * scale;
  const longitudeStep = scaleDistance(155 / (longitudeKm * scale));
  const latitudeStep = scaleDistance(110 / (kmPerDegree * scale));
  const longitudes = gridValues(longitude - centerX / (longitudeKm * scale), longitude + (width - centerX) / (longitudeKm * scale), longitudeStep);
  const latitudes = gridValues(latitude - (height - centerY) / (kmPerDegree * scale), latitude + centerY / (kmPerDegree * scale), latitudeStep);

  function courseMarker(points: Position[]) {
    const middle = Math.floor(points.length / 2);
    const [x, y] = project(points[middle]);
    const [startX, startY] = project(points[Math.max(0, middle - 2)]);
    const [endX, endY] = project(points[Math.min(middle + 2, points.length - 1)]);
    const bearing = Math.atan2(endY - startY, endX - startX) * 180 / Math.PI;
    return `translate(${x} ${y}) rotate(${bearing})`;
  }

  function constrainPan(x: number, y: number): Position {
    const limit = zoomLevels[zoomIndex] * .38;
    return [Math.max(-limit, Math.min(limit, x)), Math.max(-limit, Math.min(limit, y))];
  }

  function adjustZoom(step: number) {
    const next = Math.max(0, Math.min(zoomLevels.length - 1, zoomIndex + step));
    if (next === 0) setPan([0, 0]);
    setZoom(next);
  }

  function reset() {
    setPan([0, 0]);
    setZoom(0);
  }

  function useKeys(event: KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget) return;
    const arrows: Record<string, Position> = { ArrowLeft: [.12, 0], ArrowRight: [-.12, 0], ArrowUp: [0, .12], ArrowDown: [0, -.12] };
    const delta = arrows[event.key];
    if (delta) setPan(([x, y]) => constrainPan(x + delta[0], y + delta[1]));
    else if (event.key === "+" || event.key === "=") adjustZoom(1);
    else if (event.key === "-") adjustZoom(-1);
    else if (event.key === "Home" || event.key === "0") reset();
    else return;
    event.preventDefault();
  }

  function beginDrag(event: PointerEvent<HTMLDivElement>) {
    if (!event.isPrimary || event.button !== 0 || (event.target as Element).closest("button")) return;
    suppressClick.current = false;
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, origin: pan, moved: false };
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (!active || active.id !== event.pointerId) return;
    const dx = event.clientX - active.x;
    const dy = event.clientY - active.y;
    if (!active.moved && Math.hypot(dx, dy) < 7) return;
    if (!active.moved) {
      active.moved = true;
      suppressClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(true);
    }
    setPan(constrainPan(active.origin[0] + dx / width, active.origin[1] + dy / height));
  }

  function stopDrag() {
    drag.current = null;
    setDragging(false);
  }

  return <div
    ref={element}
    className={`atlas-canvas${dragging ? " is-dragging" : ""}${zoomIndex ? " is-zoomed" : ""}`}
    role="group"
    tabIndex={0}
    aria-label={route ? `Маршрут на карте, река ${basin}` : `Обзор реки ${basin}`}
    aria-describedby={instructions}
    onKeyDown={useKeys}
    onPointerDown={beginDrag}
    onPointerMove={moveDrag}
    onPointerUp={stopDrag}
    onPointerCancel={stopDrag}
    onLostPointerCapture={stopDrag}
  >
    <span id={instructions} className="atlas-visually-hidden">Стрелки перемещают карту, плюс и минус меняют масштаб, Home восстанавливает вид.</span>
    <svg viewBox={`0 0 ${width} ${height}`} className="atlas-svg" aria-hidden="true">
      <g className="atlas-graticule">
        {longitudes.map(value => {
          const [x] = project([value, latitude]);
          return <g key={value}><path d={`M${x} 0v${height}`}/>{x > scaleWidth + 34 && x < width - 73 && <text x={x + 5} y={height - 10}>{formatCoordinate(value, "в. д.")}</text>}</g>;
        })}
        {latitudes.map(value => {
          const [, y] = project([longitude, value]);
          return <g key={value}><path d={`M0 ${y}h${width}`}/>{y > 52 && y < height - 51 && <text x={12} y={y - 4}>{formatCoordinate(value, "с. ш.")}</text>}</g>;
        })}
      </g>
      <g className="atlas-context" fill="none">
        {data.context.map(feature => <g key={feature.label}>
          {feature.lines.map((line, index) => <polyline key={index} points={coordinates(line)}/>) }
        </g>)}
      </g>
      <g className="atlas-river" fill="none">
        {data.lines.map((line, index) => <polyline key={index} points={coordinates(line)}/>)}
      </g>
      <g fill="none">
        {reaches.map(reach => <polyline key={reach.id} className="atlas-reach-outline" points={coordinates(reach.coordinates)}/>)}
        {reaches.map(reach => <polyline key={reach.id} className={`atlas-reach atlas-reach--${reach.layer} ${reach.id === selected ? "is-selected" : ""}`} points={coordinates(reach.coordinates)}/>)}
        {reaches.filter(reach => reach.risk).map(reach => <polyline key={reach.id} className="atlas-risk-line" points={coordinates(reach.coordinates)}/>)}
        {reaches.map(reach => <path key={reach.id} className="atlas-course-marker" transform={courseMarker(reach.coordinates)} d="M -5 -5 L 6 0 L -5 5 Z"/>)}
        {reaches.map(reach => <polyline key={reach.id} className="atlas-reach-target" points={coordinates(reach.coordinates)} onClick={() => {
          if (!suppressClick.current) onSelect?.(reach.id);
        }}/>)}
      </g>
      {data.places.map(place => {
        const [x, y] = project(place.position);
        if (x < 7 || x > width - 7 || y < 28 || y > height - 25) return null;
        const isAnchor = anchors.includes(place);
        const align = x > width * .54 ? -1 : 1;
        return <g key={place.id} className={`atlas-place${isAnchor ? " atlas-place--anchor" : ""}`}>
          <circle cx={x} cy={y} r={isAnchor ? 6 : 3.5}/>
          <text x={x + align * 11} y={y} textAnchor={align === 1 ? "start" : "end"} dominantBaseline="central">{place.label}</text>
        </g>;
      })}
      <g className="atlas-scale" transform={`translate(15 ${height - 19})`}>
        <path d={`M0 4V0h${scaleWidth}v4`}/>
        <text x={scaleWidth / 2} y="-6" textAnchor="middle">{coordinateFormat.format(scaleKm)} км</text>
      </g>
    </svg>
    <span className="atlas-map-label">{route ? "Обзорная карта" : "Обзор бассейна"}<b>р. {basin}</b></span>
    <span className="atlas-north" aria-label="Север вверху"><span>С</span><svg width="13" height="19" viewBox="0 0 13 19" aria-hidden="true"><path d="M6.5 0 13 18 6.5 14 0 18Z" fill="currentColor"/><path d="M6.5 2v12L2 17Z" fill="#8095a3"/></svg></span>
    <div className="atlas-tools" role="group" aria-label="Управление картой">
      <button type="button" onClick={() => adjustZoom(1)} disabled={zoomIndex === zoomLevels.length - 1} aria-label="Увеличить масштаб" title="Увеличить масштаб"><Icon name="plus" size={17}/></button>
      <button type="button" onClick={() => adjustZoom(-1)} disabled={zoomIndex === 0} aria-label="Уменьшить масштаб" title="Уменьшить масштаб"><Icon name="minus" size={17}/></button>
      <button type="button" onClick={reset} aria-label="Вернуть исходный вид" title="Вернуть исходный вид"><Icon name="reset" size={17}/></button>
    </div>
  </div>;
}

export function AtlasSources({ data, coordinates = false }: { data: BasinData; coordinates?: boolean }) {
  return <figcaption className="atlas-sources">
    <details>
      <summary>Источники карты</summary>
      <p>Русло 1:10 млн · <a href="https://www.naturalearthdata.com/downloads/10m-physical-vectors/10m-rivers-lake-centerlines/">Natural Earth</a></p>
      <p>Населённые пункты · <a href="https://www.geonames.org/">GeoNames</a> и участники, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></p>
      {coordinates && <table>
        <thead><tr><th scope="col">Место</th><th scope="col">Широта, ° с. ш.</th><th scope="col">Долгота, ° в. д.</th></tr></thead>
        <tbody>{data.places.map(({ id, label, position: [longitude, latitude] }) => <tr key={id}>
          <th scope="row"><a href={`https://www.geonames.org/${id}/`}>{label}</a></th><td>{coordinateFormat.format(latitude)}</td><td>{coordinateFormat.format(longitude)}</td>
        </tr>)}</tbody>
      </table>}
    </details>
  </figcaption>;
}

export function BasinMap({ basin }: { basin: string }) {
  const data = basinData[basin];
  if (!data) return <p className="atlas-empty">Обзорная география бассейна пока отсутствует.</p>;

  return <figure className="atlas-figure">
    <AtlasCanvas key={basin} basin={basin} data={data}/>
    <div className="atlas-legend"><span><i className="atlas-key atlas-key--river"/>Обобщённое русло</span><span><i className="atlas-key atlas-key--context"/>Соседние реки</span><span><i className="atlas-key atlas-key--place"/>Населённый пункт</span></div>
    <AtlasSources data={data} coordinates/>
  </figure>;
}
