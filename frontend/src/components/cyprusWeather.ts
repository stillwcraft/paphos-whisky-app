import { useEffect, useState } from 'react';

// Hourly forecast grid for the Cyprus map, loaded from Open-Meteo (free, no key,
// non-commercial use). One batched request covers the whole island plus nearby sea.

export const FORECAST_DAYS = 16;
export const WEATHER_HOURS = FORECAST_DAYS * 24;

const LAT_MIN = 34.2;
const LAT_MAX = 35.9;
const LON_MIN = 31.9;
const LON_MAX = 34.8;
const LAT_STEPS = 6;
const LON_STEPS = 10;
const CACHE_TTL = 60 * 60 * 1000;

export type WeatherData = {
  /** Local (Asia/Nicosia) timestamps, `YYYY-MM-DDTHH:00`, starting today 00:00. */
  times: string[];
  /** Per hour, row-major (lat rows south→north, lon columns west→east). */
  u: Float32Array[];
  v: Float32Array[];
  precip: Float32Array[];
};

const gridLat = (row: number) => LAT_MIN + ((LAT_MAX - LAT_MIN) * row) / (LAT_STEPS - 1);
const gridLon = (col: number) => LON_MIN + ((LON_MAX - LON_MIN) * col) / (LON_STEPS - 1);

type OpenMeteoPoint = {
  hourly: { time: string[]; wind_speed_10m: (number | null)[]; wind_direction_10m: (number | null)[]; precipitation: (number | null)[] };
};

let cached: { at: number; promise: Promise<WeatherData> } | null = null;

export function loadCyprusWeather(signal?: AbortSignal): Promise<WeatherData> {
  if (cached && Date.now() - cached.at < CACHE_TTL) return cached.promise;
  const lats: string[] = [];
  const lons: string[] = [];
  for (let row = 0; row < LAT_STEPS; row++) {
    for (let col = 0; col < LON_STEPS; col++) {
      lats.push(gridLat(row).toFixed(3));
      lons.push(gridLon(col).toFixed(3));
    }
  }
  const url = 'https://api.open-meteo.com/v1/forecast'
    + `?latitude=${lats.join(',')}&longitude=${lons.join(',')}`
    + '&hourly=wind_speed_10m,wind_direction_10m,precipitation'
    + `&wind_speed_unit=ms&timezone=Asia%2FNicosia&forecast_days=${FORECAST_DAYS}`;
  const promise = fetch(url, { signal }).then(async (response) => {
    if (!response.ok) throw new Error(`Weather request failed: ${response.status}`);
    const body = await response.json() as OpenMeteoPoint[] | OpenMeteoPoint;
    const points = Array.isArray(body) ? body : [body];
    if (points.length !== lats.length) throw new Error('Unexpected weather response');
    const times = points[0].hourly.time;
    const cells = points.length;
    const u: Float32Array[] = [];
    const v: Float32Array[] = [];
    const precip: Float32Array[] = [];
    for (let hour = 0; hour < times.length; hour++) {
      const hu = new Float32Array(cells);
      const hv = new Float32Array(cells);
      const hp = new Float32Array(cells);
      for (let cell = 0; cell < cells; cell++) {
        const h = points[cell].hourly;
        const speed = h.wind_speed_10m[hour] ?? 0;
        // Meteorological direction = where the wind blows FROM; convert to the flow vector.
        const radians = ((h.wind_direction_10m[hour] ?? 0) * Math.PI) / 180;
        hu[cell] = -speed * Math.sin(radians);
        hv[cell] = -speed * Math.cos(radians);
        hp[cell] = h.precipitation[hour] ?? 0;
      }
      u.push(hu);
      v.push(hv);
      precip.push(hp);
    }
    return { times, u, v, precip } satisfies WeatherData;
  });
  const entry = { at: Date.now(), promise };
  cached = entry;
  promise.catch(() => { if (cached === entry) cached = null; });
  return promise;
}

export type WeatherSample = { u: number; v: number; precip: number };

/** Bilinear sample of one hour at a lat/lon; coordinates outside the grid clamp to its edge. */
export function sampleWeather(data: WeatherData, hour: number, lat: number, lon: number, out: WeatherSample): WeatherSample {
  const fr = Math.min(LAT_STEPS - 1, Math.max(0, ((lat - LAT_MIN) / (LAT_MAX - LAT_MIN)) * (LAT_STEPS - 1)));
  const fc = Math.min(LON_STEPS - 1, Math.max(0, ((lon - LON_MIN) / (LON_MAX - LON_MIN)) * (LON_STEPS - 1)));
  const r0 = Math.min(LAT_STEPS - 2, Math.floor(fr));
  const c0 = Math.min(LON_STEPS - 2, Math.floor(fc));
  const tr = fr - r0;
  const tc = fc - c0;
  const i00 = r0 * LON_STEPS + c0;
  const i01 = i00 + 1;
  const i10 = i00 + LON_STEPS;
  const i11 = i10 + 1;
  const mix = (a: Float32Array) =>
    (a[i00] * (1 - tc) + a[i01] * tc) * (1 - tr) + (a[i10] * (1 - tc) + a[i11] * tc) * tr;
  out.u = mix(data.u[hour]);
  out.v = mix(data.v[hour]);
  out.precip = mix(data.precip[hour]);
  return out;
}

export function useCyprusWeather(enabled: boolean): { data: WeatherData | null; loading: boolean; failed: boolean } {
  const [state, setState] = useState<{ data: WeatherData | null; failed: boolean }>({ data: null, failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled || state.data) return;
    const controller = new AbortController();
    loadCyprusWeather(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setState({ data, failed: false }); },
      () => { if (!controller.signal.aborted) setState({ data: null, failed: true }); },
    );
    return () => controller.abort();
  }, [enabled, state.data, attempt]);
  useEffect(() => {
    if (!enabled || !state.failed) return;
    const timer = window.setTimeout(() => { setState({ data: null, failed: false }); setAttempt((n) => n + 1); }, 15_000);
    return () => window.clearTimeout(timer);
  }, [enabled, state.failed]);
  return { data: state.data, loading: enabled && !state.data && !state.failed, failed: enabled && state.failed };
}
