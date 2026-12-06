import type { Position } from "./basin-data";

type StationSample = [id: string, label: string, river: "Яна" | "Индигирка",
  longitude: number, latitude: number, level: number, change: number];

// Observation-area coordinates and sample readings from the standalone map.
const samples: StationSample[] = [
  ['verkhoyansk', 'Верхоянск', 'Яна', 133.3795, 67.5608, 438, -18],
  ['boronuk', 'Боронук', 'Яна', 133.4525, 67.5808, 429, -16],
  ['batagay', 'Батагай', 'Яна', 134.6833, 67.65, 386, -12],
  ['khayysardakh', 'Хайысардах', 'Яна', 134.7426, 67.9641, 481, -8],
  ['saydy', 'Сайды', 'Яна', 134.46, 68.697, 575, 8],
  ['dzhangky', 'Джангкы', 'Яна', 135.23, 69.77, 322, -6],
  ['ust-kuyga', 'Усть-Куйга', 'Яна', 135.6667, 70.0333, 416, -9],
  ['yubileynaya', 'Юбилейная', 'Яна', 136.2167, 70.7667, 462, 13],
  ['ust-yansk', 'Усть-Янск', 'Яна', 136.4511, 70.9075, 394, 6],
  ['nizhneyansk', 'Нижнеянск', 'Яна', 136.0833, 71.35, 241, 5],
  ['yudey', 'Юэдэй', 'Яна', 136.59, 71.52, 104, 0],
  ['oymyakon', 'Оймякон', 'Индигирка', 142.81, 63.46, 168, -4],
  ['yurty', 'Юрты', 'Индигирка', 141.88, 64.05, 214, -8],
  ['indigirsky', 'Усть-Нера · Индигирский', 'Индигирка', 143.1356, 64.5453, 297, 7],
  ['khonuu', 'Хонуу', 'Индигирка', 143.22294, 66.45545, 326, 16],
  ['belaya-gora', 'Белая Гора', 'Индигирка', 146.1852, 68.53823, 548, -15],
  ['vorontsovo', 'Воронцово', 'Индигирка', 147.53, 69.57, 354, 10],
  ['chokurdakh', 'Чокурдах', 'Индигирка', 147.89693, 70.61828, 284, -7],
  ['indigirskaya', 'Индигирская · Табор', 'Индигирка', 150.2836, 71.2741, 113, 4],
  ['nemkovo', 'Немково', 'Индигирка', 150.7798, 71.4508, 96, 3]
];

export const hydrologicalStations = samples.map(([id, label, river, longitude, latitude, level, change]) => ({
  id: `hydro:${id}`, label, river, position: [longitude, latitude] satisfies Position, level, change
}));

export const hydrologicalSampleTime = '2026-09-22T00:00:00Z';
