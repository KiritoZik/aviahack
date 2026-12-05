import { useId } from "react";
import { basinData, type Position } from "./basin-data";

const width = 540;
const height = 340;
const kilometersPerDegree = 111.195;
const coordinateFormat = new Intl.NumberFormat("ru-RU", {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});

function fitProjection(positions: Position[]) {
  const longitudes = positions.map(([longitude]) => longitude);
  const latitudes = positions.map(([, latitude]) => latitude);
  const longitudeCenter = (Math.min(...longitudes) + Math.max(...longitudes)) / 2;
  const latitudeCenter = (Math.min(...latitudes) + Math.max(...latitudes)) / 2;
  const longitudeKm = kilometersPerDegree * Math.cos(latitudeCenter * Math.PI / 180);
  const horizontalRange = (Math.max(...longitudes) - Math.min(...longitudes)) * longitudeKm;
  const verticalRange = (Math.max(...latitudes) - Math.min(...latitudes)) * kilometersPerDegree;
  const scale = Math.min((width - 210) / horizontalRange, (height - 72) / verticalRange);

  return {
    scale,
    project: ([longitude, latitude]: Position): Position => [
      width / 2 + (longitude - longitudeCenter) * longitudeKm * scale,
      height / 2 - (latitude - latitudeCenter) * kilometersPerDegree * scale,
    ],
  };
}

export function BasinMap({ basin }: { basin: string }) {
  const id = useId();
  const data = basinData[basin];
  if (!data) return <p className="map-footer">Для этого бассейна нет обзорных географических данных.</p>;

  const { lines, places } = data;
  const { project, scale } = fitProjection([...lines.flat(), ...places.map(place => place.position)]);
  const scaleKm = scale * 100 > 90 ? 50 : 100;
  const scaleLength = scaleKm * scale;
  const gridSize = scale * 100;

  return <figure style={{ margin: 0 }}>
    <svg
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-labelledby={`${id}-title ${id}-description`}
      style={{ display: "block", width: "100%", maxHeight: 390, background: "#edf5f6" }}
    >
      <title id={`${id}-title`}>Бассейн реки {basin === "Яна" ? "Яны" : "Индигирки"}</title>
      <desc id={`${id}-description`}>Обзорное русло и населённые пункты. {places.map(place => place.label).join(", ")}.</desc>
      <defs>
        <pattern id={`${id}-grid`} width={gridSize} height={gridSize} patternUnits="userSpaceOnUse">
          <path d={`M ${gridSize} 0 H 0 V ${gridSize}`} fill="none" stroke="#d5e5e9" strokeWidth="1"/>
        </pattern>
      </defs>
      <rect width={width} height={height} fill={`url(#${id}-grid)`}/>
      <g fill="none" stroke="#267dae" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
        {lines.map(line => {
          const points = line.map(point => project(point).map(value => value.toFixed(1)).join(",")).join(" ");
          return <polyline key={points} points={points}/>;
        })}
      </g>
      <g fill="#17384e" fontSize="20" fontWeight="600" dominantBaseline="central">
        {places.map(place => {
          const [x, y] = project(place.position);
          const alignRight = x < width / 2 + 35;
          return <g key={place.id}>
            <circle cx={x} cy={y} r="5" stroke="#fff" strokeWidth="2.5"/>
            <text
              x={x + (alignRight ? 11 : -11)}
              y={y}
              textAnchor={alignRight ? "start" : "end"}
              stroke="#edf5f6"
              strokeWidth="4"
              strokeLinejoin="round"
              paintOrder="stroke"
            >{place.label}</text>
          </g>;
        })}
      </g>
      <g aria-hidden="true" fill="#36566c" fontSize="14" fontWeight="600">
        <text x={width - 27} y="26" textAnchor="middle">С</text>
        <path d={`M ${width - 27} 32 l -5 12 h 10 Z`}/>
        <path d={`M 22 ${height - 23} v -5 h ${scaleLength} v 5`} fill="none" stroke="currentColor" strokeWidth="1.5"/>
        <text x={22 + scaleLength / 2} y={height - 34} textAnchor="middle">{scaleKm} км</text>
      </g>
    </svg>
    <figcaption className="map-footer">
      <span>Исходное русло 1:10 млн · <a href="https://www.naturalearthdata.com/about/terms-of-use/">Natural Earth (Public Domain)</a></span>
      <span>Посёлки · <a href="https://www.geonames.org/">GeoNames</a> и участники, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></span>
      <details style={{ flexBasis: "100%" }}>
        <summary style={{ cursor: "pointer" }}>Координаты населённых пунктов</summary>
        <table aria-label={`Населённые пункты бассейна, ${basin}`} style={{ borderSpacing: "10px 4px", textAlign: "left" }}>
          <thead><tr><th scope="col">Место</th><th scope="col">Широта, ° с. ш.</th><th scope="col">Долгота, ° в. д.</th></tr></thead>
          <tbody>{places.map(({ id: placeId, label, position: [longitude, latitude] }) => <tr key={placeId}>
            <th scope="row">{label}</th>
            <td>{coordinateFormat.format(latitude)}</td>
            <td>{coordinateFormat.format(longitude)}</td>
          </tr>)}</tbody>
        </table>
      </details>
    </figcaption>
  </figure>;
}
