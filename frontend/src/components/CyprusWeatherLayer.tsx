import { useEffect, useRef } from 'react';
import L from 'leaflet';
import { useMap } from 'react-leaflet';
import { sampleWeather, type WeatherData, type WeatherSample } from './cyprusWeather.ts';

const PANE = 'cyprus-weather';
const WIND_CELL = 24; // px between wind field nodes
const RAIN_CELL = 8; // px per rain pixel before smoothing
const PX_PER_MS = 0.28; // particle step (px/frame) per m/s of wind
const FADE_ALPHA = 0.08;

// precipitation mm/h → colour stops [mm, r, g, b, a]
export const RAIN_STOPS: ReadonlyArray<readonly [number, number, number, number, number]> = [
  [0, 100, 200, 255, 0],
  [0.15, 100, 200, 255, 0],
  [0.5, 56, 152, 255, 0.4],
  [2, 64, 96, 240, 0.6],
  [5, 150, 80, 230, 0.7],
  [10, 240, 70, 200, 0.8],
];

function rainColor(mm: number, out: number[]) {
  const last = RAIN_STOPS[RAIN_STOPS.length - 1];
  if (mm >= last[0]) { out[0] = last[1]; out[1] = last[2]; out[2] = last[3]; out[3] = last[4]; return; }
  for (let i = 1; i < RAIN_STOPS.length; i++) {
    const hi = RAIN_STOPS[i];
    if (mm > hi[0]) continue;
    const lo = RAIN_STOPS[i - 1];
    const t = (mm - lo[0]) / (hi[0] - lo[0]);
    for (let k = 0; k < 4; k++) out[k] = lo[k + 1] + (hi[k + 1] - lo[k + 1]) * t;
    return;
  }
}

type Params = { data: WeatherData; hour: number; wind: boolean; rain: boolean };

export function CyprusWeatherLayer({ data, hour, wind, rain }: Params) {
  const map = useMap();
  const paramsRef = useRef<Params>({ data, hour, wind, rain });
  const refreshRef = useRef<(() => void) | null>(null);
  paramsRef.current = { data, hour, wind, rain };

  useEffect(() => {
    const pane = map.getPane(PANE) ?? map.createPane(PANE);
    pane.style.zIndex = '410';
    pane.style.pointerEvents = 'none';
    const rainCanvas = L.DomUtil.create('canvas', '', pane);
    const windCanvas = L.DomUtil.create('canvas', '', pane);
    for (const canvas of [rainCanvas, windCanvas]) {
      canvas.style.position = 'absolute';
      canvas.style.left = '0';
      canvas.style.top = '0';
      canvas.setAttribute('aria-hidden', 'true');
    }
    const rainCtx = rainCanvas.getContext('2d');
    const windCtx = windCanvas.getContext('2d');
    if (!rainCtx || !windCtx) return;
    const low = document.createElement('canvas');
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let width = 0;
    let height = 0;
    let cols = 0;
    let rows = 0;
    let fieldU = new Float32Array(0);
    let fieldV = new Float32Array(0);
    let px = new Float32Array(0);
    let py = new Float32Array(0);
    let age = new Int16Array(0);
    let life = new Int16Array(0);
    let frame = 0;
    let moving = false;
    const sample: WeatherSample = { u: 0, v: 0, precip: 0 };
    const color = [0, 0, 0, 0];

    const respawn = (i: number) => {
      px[i] = Math.random() * width;
      py[i] = Math.random() * height;
      age[i] = 0;
      life[i] = 40 + Math.floor(Math.random() * 60);
    };

    const place = () => {
      const origin = map.containerPointToLayerPoint([0, 0]);
      L.DomUtil.setPosition(rainCanvas, origin);
      L.DomUtil.setPosition(windCanvas, origin);
    };

    const resize = () => {
      const size = map.getSize();
      if (size.x === width && size.y === height) return;
      width = size.x;
      height = size.y;
      rainCanvas.width = windCanvas.width = width;
      rainCanvas.height = windCanvas.height = height;
      const count = Math.min(1800, Math.round((width * height) / 1400));
      px = new Float32Array(count);
      py = new Float32Array(count);
      age = new Int16Array(count);
      life = new Int16Array(count);
      for (let i = 0; i < count; i++) { respawn(i); age[i] = Math.floor(Math.random() * life[i]); }
    };

    const drawRain = () => {
      const { data: d, hour: h, rain: show } = paramsRef.current;
      rainCtx.clearRect(0, 0, width, height);
      if (!show || !d.precip[h]) return;
      const lw = Math.ceil(width / RAIN_CELL) + 1;
      const lh = Math.ceil(height / RAIN_CELL) + 1;
      low.width = lw;
      low.height = lh;
      const lowCtx = low.getContext('2d');
      if (!lowCtx) return;
      const image = lowCtx.createImageData(lw, lh);
      for (let y = 0; y < lh; y++) {
        for (let x = 0; x < lw; x++) {
          const ll = map.containerPointToLatLng([x * RAIN_CELL, y * RAIN_CELL]);
          sampleWeather(d, h, ll.lat, ll.lng, sample);
          rainColor(sample.precip, color);
          const o = (y * lw + x) * 4;
          image.data[o] = color[0];
          image.data[o + 1] = color[1];
          image.data[o + 2] = color[2];
          image.data[o + 3] = color[3] * 255;
        }
      }
      lowCtx.putImageData(image, 0, 0);
      rainCtx.imageSmoothingEnabled = true;
      rainCtx.imageSmoothingQuality = 'high';
      rainCtx.drawImage(low, 0, 0, lw * RAIN_CELL, lh * RAIN_CELL);
    };

    const buildField = () => {
      const { data: d, hour: h } = paramsRef.current;
      cols = Math.ceil(width / WIND_CELL) + 1;
      rows = Math.ceil(height / WIND_CELL) + 1;
      fieldU = new Float32Array(cols * rows);
      fieldV = new Float32Array(cols * rows);
      for (let y = 0; y < rows; y++) {
        for (let x = 0; x < cols; x++) {
          const ll = map.containerPointToLatLng([x * WIND_CELL, y * WIND_CELL]);
          sampleWeather(d, h, ll.lat, ll.lng, sample);
          fieldU[y * cols + x] = sample.u * PX_PER_MS;
          fieldV[y * cols + x] = -sample.v * PX_PER_MS; // screen y grows downward
        }
      }
    };

    const step = (fade: boolean) => {
      if (fade) {
        windCtx.globalCompositeOperation = 'destination-out';
        windCtx.fillStyle = `rgba(0,0,0,${FADE_ALPHA})`;
        windCtx.fillRect(0, 0, width, height);
      }
      windCtx.globalCompositeOperation = 'source-over';
      windCtx.lineWidth = 1.3;
      windCtx.strokeStyle = 'rgba(235,242,255,0.6)';
      windCtx.beginPath();
      for (let i = 0; i < px.length; i++) {
        const gx = Math.min(cols - 1, Math.max(0, Math.round(px[i] / WIND_CELL)));
        const gy = Math.min(rows - 1, Math.max(0, Math.round(py[i] / WIND_CELL)));
        const idx = gy * cols + gx;
        const nx = px[i] + fieldU[idx];
        const ny = py[i] + fieldV[idx];
        windCtx.moveTo(px[i], py[i]);
        windCtx.lineTo(nx, ny);
        px[i] = nx;
        py[i] = ny;
        if (++age[i] > life[i] || nx < 0 || ny < 0 || nx > width || ny > height) respawn(i);
      }
      windCtx.stroke();
    };

    const loop = () => {
      frame = 0;
      if (moving || !paramsRef.current.wind) return;
      step(true);
      frame = requestAnimationFrame(loop);
    };

    const refresh = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      resize();
      place();
      windCtx.clearRect(0, 0, width, height);
      drawRain();
      if (!paramsRef.current.wind) return;
      buildField();
      if (reduceMotion) {
        for (let i = 0; i < 40; i++) step(false);
      } else {
        frame = requestAnimationFrame(loop);
      }
    };
    refreshRef.current = refresh;

    const hide = () => {
      moving = true;
      cancelAnimationFrame(frame);
      frame = 0;
      windCtx.clearRect(0, 0, width, height);
    };
    const zoomHide = () => { hide(); rainCanvas.style.visibility = 'hidden'; };
    const show = () => { moving = false; rainCanvas.style.visibility = ''; refresh(); };

    map.on('movestart', hide);
    map.on('zoomstart', zoomHide);
    map.on('moveend zoomend resize', show);
    refresh();

    return () => {
      map.off('movestart', hide);
      map.off('zoomstart', zoomHide);
      map.off('moveend zoomend resize', show);
      cancelAnimationFrame(frame);
      refreshRef.current = null;
      rainCanvas.remove();
      windCanvas.remove();
    };
  }, [map]);

  useEffect(() => { refreshRef.current?.(); }, [data, hour, wind, rain]);

  return null;
}
