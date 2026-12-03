import { useEffect, useMemo, useState } from 'react';

// Hourly forecast grids for the Cyprus weather layer, all from Open-Meteo (free, no key,
// non-commercial use): forecast (wind, rain, temperature), marine (waves), air quality (dust).

export const FORECAST_DAYS = 16;
export const AIR_FORECAST_DAYS = 7;

const LAT_MIN = 34.2;
const LAT_MAX = 35.9;
const LON_MIN = 31.9;
const LON_MAX = 34.8;
const LAT_STEPS = 6;
const LON_STEPS = 10;
const CACHE_TTL = 60 * 60 * 1000;

export type WeatherLayerId = 'rain' | 'wind' | 'temp' | 'waves' | 'dust' | 'events';

/** One value per grid cell (row-major, south→north, west→east); NaN = no data (e.g. land for waves). */
export type Dataset<K extends string> = {
  index: Map<string, number>;
  times: string[];
  fields: Record<K, Float32Array[]>;
};
export type Forecast = Dataset<'u' | 'v' | 'precip'>;
export type Marine = Dataset<'wave' | 'wu' | 'wv'>;
export type Cities = Dataset<'temp'>;
export type SeaPoints = Dataset<'wave'>;
export type Air = Dataset<'dust'>;

export type WeatherFrame = {
  u: Float32Array | null;
  v: Float32Array | null;
  precip: Float32Array | null;
  wave: Float32Array | null;
  /** Unit vector of the direction waves travel towards (east, north). */
  wu: Float32Array | null;
  wv: Float32Array | null;
  /** Temperature per entry of CITIES. */
  cityTemp: Float32Array | null;
  /** Wave height (m) per entry of SEA_POINTS. */
  seaWave: Float32Array | null;
  dust: Float32Array | null;
};

const gridLat = (row: number) => LAT_MIN + ((LAT_MAX - LAT_MIN) * row) / (LAT_STEPS - 1);
const gridLon = (col: number) => LON_MIN + ((LON_MAX - LON_MIN) * col) / (LON_STEPS - 1);

type Point = { hourly: { time: string[] } & Record<string, (number | string | null)[]> };

const cache = new Map<string, { at: number; promise: Promise<unknown> }>();

function cached<T>(key: string, create: () => Promise<T>): Promise<T> {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < CACHE_TTL) return hit.promise as Promise<T>;
  const entry = { at: Date.now(), promise: create() };
  cache.set(key, entry);
  entry.promise.catch(() => { if (cache.get(key) === entry) cache.delete(key); });
  return entry.promise as Promise<T>;
}

function gridCoords(): { lats: string[]; lons: string[] } {
  const lats: string[] = [];
  const lons: string[] = [];
  for (let row = 0; row < LAT_STEPS; row++) {
    for (let col = 0; col < LON_STEPS; col++) {
      lats.push(gridLat(row).toFixed(3));
      lons.push(gridLon(col).toFixed(3));
    }
  }
  return { lats, lons };
}

async function fetchGrid(
  base: string, vars: string[], days: number, signal?: AbortSignal, coords = gridCoords(),
): Promise<Point[]> {
  const { lats, lons } = coords;
  const url = `${base}?latitude=${lats.join(',')}&longitude=${lons.join(',')}`
    + `&hourly=${vars.join(',')}&timezone=Asia%2FNicosia&forecast_days=${days}`;
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`Weather request failed: ${response.status}`);
  const body = await response.json() as Point[] | Point;
  const points = Array.isArray(body) ? body : [body];
  if (points.length !== lats.length) throw new Error('Unexpected weather response');
  return points;
}

function toDataset<K extends string>(
  points: Point[],
  pick: Record<K, (point: Point, hour: number) => number>,
): Dataset<K> {
  const times = points[0].hourly.time;
  const keys = Object.keys(pick) as K[];
  const fields = Object.fromEntries(keys.map((key) => [key, [] as Float32Array[]])) as Record<K, Float32Array[]>;
  for (let hour = 0; hour < times.length; hour++) {
    for (const key of keys) {
      const arr = new Float32Array(points.length);
      for (let cell = 0; cell < points.length; cell++) arr[cell] = pick[key](points[cell], hour);
      fields[key].push(arr);
    }
  }
  return { times, index: new Map(times.map((time, i) => [time, i])), fields };
}

const num = (point: Point, name: string, hour: number): number => {
  const value = point.hourly[name]?.[hour];
  return typeof value === 'number' ? value : Number.NaN;
};

export function loadForecast(signal?: AbortSignal): Promise<Forecast> {
  return cached('forecast', async () => toDataset(
    await fetchGrid('https://api.open-meteo.com/v1/forecast',
      ['wind_speed_10m', 'wind_direction_10m', 'precipitation'], FORECAST_DAYS, signal),
    {
      // Meteorological direction = where the wind blows FROM; convert to the flow vector (m/s).
      u: (p, h) => -num(p, 'wind_speed_10m', h) * Math.sin((num(p, 'wind_direction_10m', h) * Math.PI) / 180),
      v: (p, h) => -num(p, 'wind_speed_10m', h) * Math.cos((num(p, 'wind_direction_10m', h) * Math.PI) / 180),
      precip: (p, h) => num(p, 'precipitation', h),
    },
  ));
}

export function loadMarine(signal?: AbortSignal): Promise<Marine> {
  return cached('marine', async () => toDataset(
    await fetchGrid('https://marine-api.open-meteo.com/v1/marine', ['wave_height', 'wave_direction'], FORECAST_DAYS, signal),
    {
      wave: (p, h) => num(p, 'wave_height', h),
      // wave_direction is where waves come FROM; flip to the direction they travel towards.
      wu: (p, h) => -Math.sin((num(p, 'wave_direction', h) * Math.PI) / 180),
      wv: (p, h) => -Math.cos((num(p, 'wave_direction', h) * Math.PI) / 180),
    },
  ));
}

export type City = { id: string; lat: number; lon: number; major: boolean };

/** Cities and regions that get a temperature label on the map; `major` ones show at every zoom. */
export const CITIES: readonly City[] = [
  { id: 'nicosia', lat: 35.1856, lon: 33.3823, major: true },
  { id: 'limassol', lat: 34.6841, lon: 33.0379, major: true },
  { id: 'larnaca', lat: 34.9229, lon: 33.6233, major: true },
  { id: 'paphos', lat: 34.7754, lon: 32.4245, major: true },
  { id: 'famagusta', lat: 35.1149, lon: 33.9419, major: true },
  { id: 'kyrenia', lat: 35.3364, lon: 33.3199, major: true },
  { id: 'polis', lat: 35.0364, lon: 32.4258, major: false },
  { id: 'ayia_napa', lat: 34.9823, lon: 34.0006, major: false },
  { id: 'troodos', lat: 34.9167, lon: 32.8667, major: false },
  { id: 'karpasia', lat: 35.5967, lon: 34.3833, major: false },
];

// Exact point forecasts (with Open-Meteo's elevation correction) instead of the coarse grid.
export function loadCityTemps(signal?: AbortSignal): Promise<Cities> {
  return cached('cities', async () => toDataset(
    await fetchGrid('https://api.open-meteo.com/v1/forecast', ['temperature_2m'], FORECAST_DAYS, signal, {
      lats: CITIES.map((city) => city.lat.toFixed(4)),
      lons: CITIES.map((city) => city.lon.toFixed(4)),
    }),
    { temp: (p, h) => num(p, 'temperature_2m', h) },
  ));
}

export function loadAir(signal?: AbortSignal): Promise<Air> {
  return cached('air', async () => toDataset(
    await fetchGrid('https://air-quality-api.open-meteo.com/v1/air-quality', ['dust'], AIR_FORECAST_DAYS, signal),
    { dust: (p, h) => num(p, 'dust', h) },
  ));
}

export type SeaPoint = { id: string; lat: number; lon: number };

/** Offshore points (near the main towns and in open sea) that get a wave-height label on the map. */
export const SEA_POINTS: readonly SeaPoint[] = [
  { id: 'paphos', lat: 34.72, lon: 32.2 },
  { id: 'polis', lat: 35.25, lon: 32.4 },
  { id: 'limassol', lat: 34.55, lon: 33.03 },
  { id: 'larnaca', lat: 34.82, lon: 33.8 },
  { id: 'famagusta', lat: 35.15, lon: 34.15 },
  { id: 'kyrenia', lat: 35.5, lon: 33.3 },
  { id: 'south', lat: 34.25, lon: 33.0 },
  { id: 'west', lat: 34.95, lon: 31.95 },
  { id: 'north', lat: 35.85, lon: 33.35 },
  { id: 'east', lat: 34.9, lon: 34.6 },
  { id: 'karpasia', lat: 35.85, lon: 34.5 },
];

export function loadSeaWaves(signal?: AbortSignal): Promise<SeaPoints> {
  return cached('sea-points', async () => toDataset(
    await fetchGrid('https://marine-api.open-meteo.com/v1/marine', ['wave_height'], FORECAST_DAYS, signal, {
      lats: SEA_POINTS.map((point) => point.lat.toFixed(3)),
      lons: SEA_POINTS.map((point) => point.lon.toFixed(3)),
    }),
    { wave: (p, h) => num(p, 'wave_height', h) },
  ));
}

export type Source<T> = { data: T | null; loading: boolean; failed: boolean };

function useSource<T>(enabled: boolean, load: (signal: AbortSignal) => Promise<T>): Source<T> {
  const [state, setState] = useState<{ data: T | null; failed: boolean }>({ data: null, failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled || state.data) return;
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setState({ data, failed: false }); },
      () => { if (!controller.signal.aborted) setState({ data: null, failed: true }); },
    );
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `load` is a stable module function
  }, [enabled, state.data, attempt]);
  useEffect(() => {
    if (!enabled || !state.failed) return;
    const timer = window.setTimeout(() => { setState({ data: null, failed: false }); setAttempt((n) => n + 1); }, 5_000);
    return () => window.clearTimeout(timer);
  }, [enabled, state.failed]);
  return { data: state.data, loading: enabled && !state.data && !state.failed, failed: enabled && state.failed };
}

export function useWeatherSources(active: boolean, layers: Record<WeatherLayerId, boolean>) {
  const forecast = useSource(active && (layers.rain || layers.wind), loadForecast);
  const marine = useSource(active && layers.waves, loadMarine);
  const cities = useSource(active && layers.temp, loadCityTemps);
  const seaPoints = useSource(active && layers.waves, loadSeaWaves);
  const air = useSource(active && layers.dust, loadAir);
  return { forecast, marine, air, cities, seaPoints };
}

const EMPTY_FRAME: WeatherFrame = {
  u: null, v: null, precip: null, wave: null, wu: null, wv: null, cityTemp: null, seaWave: null, dust: null,
};

/** All fields for one forecast hour (`key` = local `YYYY-MM-DDTHH:00`); missing sources give null. */
export function useWeatherFrame(
  forecast: Forecast | null, marine: Marine | null, air: Air | null, cities: Cities | null, seaPoints: SeaPoints | null, key: string | null,
): WeatherFrame {
  return useMemo(() => {
    if (!key) return EMPTY_FRAME;
    const f = forecast?.index.get(key);
    const m = marine?.index.get(key);
    const a = air?.index.get(key);
    const c = cities?.index.get(key);
    const sp = seaPoints?.index.get(key);
    return {
      u: forecast && f !== undefined ? forecast.fields.u[f] : null,
      v: forecast && f !== undefined ? forecast.fields.v[f] : null,
      precip: forecast && f !== undefined ? forecast.fields.precip[f] : null,
      wave: marine && m !== undefined ? marine.fields.wave[m] : null,
      wu: marine && m !== undefined ? marine.fields.wu[m] : null,
      wv: marine && m !== undefined ? marine.fields.wv[m] : null,
      cityTemp: cities && c !== undefined ? cities.fields.temp[c] : null,
      seaWave: seaPoints && sp !== undefined ? seaPoints.fields.wave[sp] : null,
      dust: air && a !== undefined ? air.fields.dust[a] : null,
    };
  }, [forecast, marine, air, cities, seaPoints, key]);
}

/**
 * Bilinear sample at lat/lon. Cells without data (NaN) are skipped and the rest re-weighted;
 * returns NaN when less than `minWeight` of the weight has data.
 */
export function sampleField(arr: Float32Array, lat: number, lon: number, minWeight = 0.5): number {
  const fr = Math.min(LAT_STEPS - 1, Math.max(0, ((lat - LAT_MIN) / (LAT_MAX - LAT_MIN)) * (LAT_STEPS - 1)));
  const fc = Math.min(LON_STEPS - 1, Math.max(0, ((lon - LON_MIN) / (LON_MAX - LON_MIN)) * (LON_STEPS - 1)));
  const r0 = Math.min(LAT_STEPS - 2, Math.floor(fr));
  const c0 = Math.min(LON_STEPS - 2, Math.floor(fc));
  const tr = fr - r0;
  const tc = fc - c0;
  const i00 = r0 * LON_STEPS + c0;
  let sum = 0;
  let weight = 0;
  const add = (i: number, w: number) => {
    const value = arr[i];
    if (value === value) { sum += value * w; weight += w; }
  };
  add(i00, (1 - tc) * (1 - tr));
  add(i00 + 1, tc * (1 - tr));
  add(i00 + LON_STEPS, (1 - tc) * tr);
  add(i00 + LON_STEPS + 1, tc * tr);
  return weight < minWeight ? Number.NaN : sum / weight;
}

const nicosiaParts = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Nicosia', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hourCycle: 'h23',
});

/** Current Nicosia date key (`YYYY-MM-DD`) and hour. */
export function nicosiaNow(now: number): { date: string; hour: number } {
  const parts = nicosiaParts.formatToParts(new Date(now));
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? '00';
  return { date: `${part('year')}-${part('month')}-${part('day')}`, hour: Number(part('hour')) };
}

export function addDays(date: string, days: number): string {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

export function hourKey(date: string, hour: number): string {
  return `${date}T${String(hour).padStart(2, '0')}:00`;
}
