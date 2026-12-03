import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import type { LatLng } from 'leaflet';
import { CircleMarker } from 'react-leaflet';
import { useTranslation } from 'react-i18next';
import { RAIN_STOPS } from './CyprusWeatherLayer.tsx';
import {
  addDays, FORECAST_DAYS, hourKey, nicosiaNow, sampleField, useWeatherFrame, useWeatherSources,
  type WeatherFrame, type WeatherLayerId,
} from './cyprusWeather.ts';

const CHIP_WIDTH = 52;
const SWIPE_STEP = 40; // px of horizontal drag per day

export const WEATHER_LAYER_IDS: readonly WeatherLayerId[] = ['rain', 'wind', 'temp', 'waves', 'dust', 'events'];
const DEFAULT_LAYERS: Record<WeatherLayerId, boolean> = { rain: true, wind: false, temp: true, waves: false, dust: false, events: false };

const hasData = (arr: Float32Array | null) => arr !== null && arr.some((value) => value === value);

export type WeatherController = ReturnType<typeof useWeatherController>;

export function useWeatherController(active: boolean, now: number) {
  const [layers, setLayers] = useState(DEFAULT_LAYERS);
  const [day, setDay] = useState(0);
  const [hour, setHour] = useState(() => nicosiaNow(Date.now()).hour);
  const [playing, setPlaying] = useState(false);
  const [probe, setProbe] = useState<LatLng | null>(null);
  const sources = useWeatherSources(active, layers);
  const today = nicosiaNow(now).date;
  const date = addDays(today, day);
  const frame = useWeatherFrame(sources.forecast.data, sources.marine.data, sources.air.data, sources.cities.data, hourKey(date, hour));

  useEffect(() => {
    if (!active || !playing) return;
    const timer = window.setInterval(() => setHour((current) => (current + 1) % 24), 700);
    return () => window.clearInterval(timer);
  }, [active, playing]);
  useEffect(() => { if (!active) setPlaying(false); }, [active]);

  const toggle = useCallback((id: WeatherLayerId) => setLayers((current) => ({ ...current, [id]: !current[id] })), []);
  // Any date interaction (tap or swipe) stops hour playback.
  const changeDay = useCallback((next: number) => {
    setPlaying(false);
    setDay(Math.min(FORECAST_DAYS - 1, Math.max(0, next)));
  }, []);

  return { layers, toggle, day, changeDay, date, hour, setHour, playing, setPlaying, probe, setProbe, sources, frame };
}

function Icon({ id }: { id: WeatherLayerId }) {
  const paths: Record<WeatherLayerId, ReactNode> = {
    rain: <><path d="M7 14a4 4 0 1 1 .9-7.9A5.5 5.5 0 0 1 18.5 8 3.5 3.5 0 0 1 18 14Z" /><path d="m9 17-1 2.5m5-2.5-1 2.5m5-2.5-1 2.5" /></>,
    wind: <path d="M3 8h10a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h7a2.5 2.5 0 1 1-2.5 2.5" />,
    temp: <><path d="M10 13.5V5a2 2 0 1 1 4 0v8.5a4 4 0 1 1-4 0Z" /><path d="M12 9v7" /></>,
    waves: <path d="M3 8c2 0 2-2 4.5-2S10 8 12 8s2.5-2 4.5-2S19 8 21 8M3 13c2 0 2-2 4.5-2S10 13 12 13s2.5-2 4.5-2S19 13 21 13M3 18c2 0 2-2 4.5-2S10 18 12 18s2.5-2 4.5-2S19 18 21 18" />,
    events: <><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M8 3v4m8-4v4M4 10h16" /><path strokeWidth="2.6" d="M9 15h.01M12 15h.01M15 15h.01" /></>,
    dust: <path strokeWidth="2.6" d="M5 7h.01M10 5h.01M15 7h.01M20 5h.01M7 12h.01M12 11h.01M17 12h.01M5 17h.01M10 16h.01M15 17h.01M20 16h.01" />,
  };
  return (
    <svg aria-hidden="true" className="h-6 w-6" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.8" viewBox="0 0 24 24">
      {paths[id]}
    </svg>
  );
}

function DateStrip({ day, today, lang, onChange }: { day: number; today: string; lang: string; onChange: (day: number) => void }) {
  const { t } = useTranslation();
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ x: number; moved: boolean } | null>(null);
  const days = useMemo(() => Array.from({ length: FORECAST_DAYS }, (_, index) => {
    const date = new Date(`${addDays(today, index)}T12:00:00Z`);
    return {
      weekday: index === 0 ? t('cyprus_map.today') : date.toLocaleDateString(lang, { timeZone: 'UTC', weekday: 'short' }),
      label: date.toLocaleDateString(lang, { timeZone: 'UTC', day: 'numeric', month: 'short' }),
    };
  }), [today, lang, t]);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    drag.current = { x: event.clientX, moved: false };
    setDragging(true);
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const state = drag.current;
    if (!state) return;
    const steps = Math.trunc((state.x - event.clientX) / SWIPE_STEP);
    if (steps === 0) return;
    if (!state.moved) event.currentTarget.setPointerCapture(event.pointerId);
    state.moved = true;
    state.x -= steps * SWIPE_STEP; // swipe left → next day, swipe right → previous day
    onChange(day + steps);
  };
  const onPointerEnd = () => { setDragging(false); window.setTimeout(() => { drag.current = null; }, 0); };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'ArrowLeft') { event.preventDefault(); onChange(day - 1); }
    if (event.key === 'ArrowRight') { event.preventDefault(); onChange(day + 1); }
  };

  return (
    <div
      role="group"
      tabIndex={0}
      aria-label={t('cyprus_map.weather_date')}
      aria-roledescription={t('cyprus_map.weather_date_hint')}
      onKeyDown={onKeyDown}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      style={{ touchAction: 'pan-y', maskImage: 'linear-gradient(to right, transparent, #000 18%, #000 82%, transparent)', WebkitMaskImage: 'linear-gradient(to right, transparent, #000 18%, #000 82%, transparent)' }}
      className="relative h-12 select-none overflow-hidden rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-[#C5A059]/60"
    >
      <div
        className="absolute left-1/2 top-0 flex h-full"
        style={{ transform: `translateX(${-(day + 0.5) * CHIP_WIDTH}px)`, transition: dragging ? 'none' : 'transform 0.2s ease-out' }}
      >
        {days.map((item, index) => (
          <button
            key={index}
            type="button"
            tabIndex={-1}
            aria-pressed={index === day}
            aria-label={`${item.weekday}, ${item.label}`}
            onClick={() => { if (!drag.current?.moved) onChange(index); }}
            style={{ width: CHIP_WIDTH }}
            className="flex h-full shrink-0 flex-col items-center justify-center px-0.5"
          >
            <span className={`flex h-full w-full flex-col items-center justify-center rounded-lg text-[11px] leading-tight ${index === day ? 'border border-[#C5A059] bg-[#C5A059]/20 font-medium text-[#F4D79B]' : 'text-slate-400'}`}>
              <span className="truncate">{item.weekday}</span>
              <span className="truncate">{item.label}</span>
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

export function WeatherPanel({ controller, lang }: { controller: WeatherController; lang: string }) {
  const { t } = useTranslation();
  const { layers, toggle, day, changeDay, hour, setHour, playing, setPlaying, probe, sources, frame } = controller;
  const today = nicosiaNow(Date.now()).date;

  const loading = sources.forecast.loading || sources.marine.loading || sources.air.loading || sources.cities.loading;
  const failed = sources.forecast.failed || sources.marine.failed || sources.air.failed || sources.cities.failed;
  const missing = WEATHER_LAYER_IDS.filter((id) => {
    if (!layers[id] || id === 'events') return false;
    if (id === 'waves') return sources.marine.data !== null && !hasData(frame.wave);
    if (id === 'dust') return sources.air.data !== null && !hasData(frame.dust);
    if (id === 'temp') return sources.cities.data !== null && !hasData(frame.cityTemp);
    return sources.forecast.data !== null && !hasData(id === 'rain' ? frame.precip : frame.u);
  });

  return (
    <div className="pointer-events-auto flex min-w-0 flex-1 flex-col gap-2">
      <div role="group" aria-label={t('cyprus_map.weather_layers')} className="flex justify-center gap-2">
        {WEATHER_LAYER_IDS.map((id) => (
          <button
            key={id}
            type="button"
            aria-pressed={layers[id]}
            aria-label={t(`cyprus_map.weather_layer_${id}`)}
            title={t(`cyprus_map.weather_layer_${id}`)}
            onClick={() => toggle(id)}
            className={`flex aspect-square min-w-0 max-w-11 flex-1 items-center justify-center rounded-full border shadow-lg backdrop-blur-md transition-colors ${layers[id]
              ? 'border-[#C5A059] bg-[#C5A059]/30 text-[#F4D79B]' : 'border-[#6E6D6A] bg-[#141417]/90 text-slate-400'}`}
          >
            <Icon id={id} />
          </button>
        ))}
      </div>
      <div className="rounded-xl border border-[#C5A059]/40 bg-[#141417]/95 px-3 py-2 text-xs text-slate-200 shadow-lg backdrop-blur-md">
        <DateStrip day={day} today={today} lang={lang} onChange={changeDay} />
        <div className="mt-1 flex items-center gap-2">
          <button
            type="button"
            aria-label={t(playing ? 'cyprus_map.weather_pause' : 'cyprus_map.weather_play')}
            onClick={() => setPlaying(!playing)}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#C5A059]/50 text-[#C5A059]"
          >
            <svg aria-hidden="true" className="h-4 w-4" fill="currentColor" viewBox="0 0 24 24">
              {playing ? <path d="M7 5h4v14H7zM13 5h4v14h-4z" /> : <path d="M8 5v14l11-7z" />}
            </svg>
          </button>
          <input
            type="range" min={0} max={23} step={1} value={hour}
            aria-label={t('cyprus_map.weather_hour')}
            aria-valuetext={`${String(hour).padStart(2, '0')}:00`}
            onChange={(event) => { setPlaying(false); setHour(Number(event.target.value)); }}
            className="h-6 min-w-0 flex-1 accent-[#C5A059]"
          />
          <span className="w-11 shrink-0 text-right tabular-nums text-[#D9BD82]">{String(hour).padStart(2, '0')}:00</span>
        </div>
        {layers.rain && (
          <div className="mt-1 flex items-center gap-2 text-[10px] text-slate-400">
            <span>{t('cyprus_map.weather_layer_rain')}</span>
            <span
              aria-hidden="true"
              className="h-1.5 flex-1 rounded-full"
              style={{ background: `linear-gradient(to right, ${RAIN_STOPS.slice(2).map(([, r, g, b]) => `rgb(${r},${g},${b})`).join(',')})` }}
            />
            <span>0.5 → 10+ {t('cyprus_map.weather_unit_mmh')}</span>
          </div>
        )}
        <p role="status" className="mt-1 min-h-4 text-[11px] text-slate-400">
          {failed ? <span className="text-red-300">{t('cyprus_map.weather_error')}</span>
            : loading ? t('cyprus_map.weather_loading')
              : missing.length > 0 ? t('cyprus_map.weather_no_data', { layers: missing.map((id) => t(`cyprus_map.weather_layer_${id}`)).join(', ') })
                : probe ? <ProbeReadout frame={frame} layers={layers} point={probe} />
                  : t('cyprus_map.weather_probe_hint')}
        </p>
      </div>
    </div>
  );
}

function ProbeReadout({ frame, layers, point }: { frame: WeatherFrame; layers: Record<WeatherLayerId, boolean>; point: LatLng }) {
  const { t } = useTranslation();
  const at = (arr: Float32Array | null) => arr ? sampleField(arr, point.lat, point.lng) : Number.NaN;
  const parts: string[] = [];
  const temp = at(frame.temp);
  if (layers.temp && temp === temp) parts.push(`${Math.round(temp)}°C`);
  const u = at(frame.u);
  const v = at(frame.v);
  if (layers.wind && u === u && v === v) parts.push(`${Math.round(Math.hypot(u, v))} ${t('cyprus_map.weather_unit_ms')}`);
  const rain = at(frame.precip);
  if (layers.rain && rain === rain) parts.push(`${rain.toFixed(1)} ${t('cyprus_map.weather_unit_mmh')}`);
  const wave = at(frame.wave);
  if (layers.waves && wave === wave) parts.push(`${wave.toFixed(1)} ${t('cyprus_map.weather_unit_m')}`);
  const dust = at(frame.dust);
  if (layers.dust && dust === dust) parts.push(`${Math.round(dust)} µg/m³`);
  return <span className="text-slate-200">{parts.length > 0 ? parts.join(' · ') : t('cyprus_map.weather_probe_empty')}</span>;
}

export function WeatherProbeMarker({ point }: { point: LatLng | null }) {
  if (!point) return null;
  return (
    <CircleMarker
      center={point}
      radius={6}
      interactive={false}
      pane="markerPane"
      pathOptions={{ color: '#141417', weight: 2, fillColor: '#F4D79B', fillOpacity: 1 }}
    />
  );
}
