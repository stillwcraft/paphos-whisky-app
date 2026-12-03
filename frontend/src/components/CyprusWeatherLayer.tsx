import { useEffect, useRef } from 'react';
import L from 'leaflet';
import { useMap } from 'react-leaflet';
import { CYPRUS_LAND_RINGS } from './cyprusLand.ts';
import { sampleField, type WeatherFrame, type WeatherLayerId } from './cyprusWeather.ts';

const PANE = 'cyprus-weather';
const FLOW_CELL = 24; // px between flow field nodes
const FILL_CELL = 8; // px per colour-fill pixel before smoothing
const WIND_PX_PER_MS = 0.28; // wind particle step (px/frame) per m/s

type Stop = readonly [number, number, number, number, number]; // value, r, g, b, a

// Each colour layer maps a value to an RGBA stop ramp.
export const RAIN_STOPS: readonly Stop[] = [ // mm/h
  [0, 100, 200, 255, 0], [0.15, 100, 200, 255, 0], [0.5, 56, 152, 255, 0.4],
  [2, 64, 96, 240, 0.6], [5, 150, 80, 230, 0.7], [10, 240, 70, 200, 0.8],
];
export const TEMP_STOPS: readonly Stop[] = [ // °C, used for the city label accents
  [-5, 120, 90, 240, 1], [5, 80, 150, 250, 1], [12, 70, 205, 230, 1], [18, 110, 215, 130, 1],
  [24, 245, 215, 80, 1], [30, 250, 150, 60, 1], [38, 235, 70, 60, 1],
];
export const WAVE_STOPS: readonly Stop[] = [ // m — faint sea tint under the moving water
  [0, 30, 160, 170, 0], [0.3, 30, 160, 170, 0.03], [1, 60, 205, 195, 0.07], [2, 120, 225, 220, 0.11], [4, 200, 245, 240, 0.16],
];
export const DUST_STOPS: readonly Stop[] = [ // µg/m³
  [0, 210, 160, 80, 0], [15, 210, 160, 80, 0.15], [60, 205, 130, 55, 0.4], [200, 185, 85, 40, 0.6], [500, 150, 50, 35, 0.75],
];

function ramp(stops: readonly Stop[], value: number, out: number[]) {
  const first = stops[0];
  const last = stops[stops.length - 1];
  if (!(value > first[0])) { out[0] = first[1]; out[1] = first[2]; out[2] = first[3]; out[3] = first[4]; return; }
  if (value >= last[0]) { out[0] = last[1]; out[1] = last[2]; out[2] = last[3]; out[3] = last[4]; return; }
  for (let i = 1; i < stops.length; i++) {
    const hi = stops[i];
    if (value > hi[0]) continue;
    const lo = stops[i - 1];
    const t = (value - lo[0]) / (hi[0] - lo[0]);
    for (let k = 0; k < 4; k++) out[k] = lo[k + 1] + (hi[k + 1] - lo[k + 1]) * t;
    return;
  }
}

export function tempColor(celsius: number): string {
  const out = [0, 0, 0, 0];
  ramp(TEMP_STOPS, celsius, out);
  return `rgb(${Math.round(out[0])},${Math.round(out[1])},${Math.round(out[2])})`;
}

/** Fills `out` with the particle velocity (px/frame, screen axes) at a point; false = no flow here. */
type FlowSampler = (lat: number, lng: number, out: number[]) => boolean;

type FlowStyle = {
  maxCount: number;
  areaPerParticle: number;
  stroke: string;
  lineWidth: number;
  fade: number;
  minLife: number;
  maxLife: number;
};

/** Particle trails advected by a velocity field, drawn on their own canvas. */
class Flow {
  private ctx: CanvasRenderingContext2D;
  private width = 0;
  private height = 0;
  private cols = 0;
  private rows = 0;
  private fu = new Float32Array(0);
  private fv = new Float32Array(0);
  private valid: number[] = [];
  private px = new Float32Array(0);
  private py = new Float32Array(0);
  private age = new Int16Array(0);
  private life = new Int16Array(0);
  active = false;
  /** Pixels where particles must not be drawn (e.g. land for waves). */
  blocked: ((x: number, y: number) => boolean) | null = null;

  constructor(readonly canvas: HTMLCanvasElement, private style: FlowStyle) {
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('2d canvas unavailable');
    this.ctx = ctx;
  }

  resize(width: number, height: number) {
    if (width === this.width && height === this.height) return;
    this.width = this.canvas.width = width;
    this.height = this.canvas.height = height;
    const count = Math.min(this.style.maxCount, Math.round((width * height) / this.style.areaPerParticle));
    this.px = new Float32Array(count);
    this.py = new Float32Array(count);
    this.age = new Int16Array(count);
    this.life = new Int16Array(count);
    this.needSeed = true;
  }

  private needSeed = true;

  clear() { this.ctx.clearRect(0, 0, this.width, this.height); }

  /** Rebuild the velocity field for the current map view; returns false when there is no flow at all. */
  build(map: L.Map, sampler: FlowSampler): boolean {
    this.cols = Math.ceil(this.width / FLOW_CELL) + 1;
    this.rows = Math.ceil(this.height / FLOW_CELL) + 1;
    this.fu = new Float32Array(this.cols * this.rows);
    this.fv = new Float32Array(this.cols * this.rows);
    this.valid = [];
    const out = [0, 0];
    for (let y = 0; y < this.rows; y++) {
      for (let x = 0; x < this.cols; x++) {
        const ll = map.containerPointToLatLng([x * FLOW_CELL, y * FLOW_CELL]);
        const i = y * this.cols + x;
        if (sampler(ll.lat, ll.lng, out)) {
          this.fu[i] = out[0];
          this.fv[i] = out[1];
          this.valid.push(i);
        } else {
          this.fu[i] = Number.NaN;
        }
      }
    }
    if (this.valid.length === 0) return false;
    if (this.needSeed) {
      for (let i = 0; i < this.px.length; i++) { this.respawn(i); this.age[i] = Math.floor(Math.random() * this.life[i]); }
      this.needSeed = false;
    }
    return true;
  }

  private respawn(i: number) {
    for (let attempt = 0; attempt < 8; attempt++) {
      const cell = this.valid[Math.floor(Math.random() * this.valid.length)];
      this.px[i] = ((cell % this.cols) + Math.random() - 0.5) * FLOW_CELL;
      this.py[i] = (Math.floor(cell / this.cols) + Math.random() - 0.5) * FLOW_CELL;
      if (!this.blocked?.(this.px[i], this.py[i])) break;
    }
    this.age[i] = 0;
    this.life[i] = this.style.minLife + Math.floor(Math.random() * (this.style.maxLife - this.style.minLife));
  }

  step(fade: boolean) {
    const { ctx, style } = this;
    if (fade) {
      ctx.globalCompositeOperation = 'destination-out';
      ctx.fillStyle = `rgba(0,0,0,${style.fade})`;
      ctx.fillRect(0, 0, this.width, this.height);
    }
    ctx.globalCompositeOperation = 'source-over';
    ctx.lineWidth = style.lineWidth;
    ctx.strokeStyle = style.stroke;
    ctx.lineCap = 'round';
    ctx.beginPath();
    for (let i = 0; i < this.px.length; i++) {
      const gx = Math.min(this.cols - 1, Math.max(0, Math.round(this.px[i] / FLOW_CELL)));
      const gy = Math.min(this.rows - 1, Math.max(0, Math.round(this.py[i] / FLOW_CELL)));
      const idx = gy * this.cols + gx;
      const du = this.fu[idx];
      if (du !== du) { this.respawn(i); continue; } // drifted onto land / no-data cell
      const nx = this.px[i] + du;
      const ny = this.py[i] + this.fv[idx];
      ctx.moveTo(this.px[i], this.py[i]);
      ctx.lineTo(nx, ny);
      this.px[i] = nx;
      this.py[i] = ny;
      if (++this.age[i] > this.life[i] || nx < 0 || ny < 0 || nx > this.width || ny > this.height || this.blocked?.(nx, ny)) this.respawn(i);
    }
    ctx.stroke();
  }
}

type Params = { frame: WeatherFrame; layers: Record<WeatherLayerId, boolean> };

export function CyprusWeatherLayer({ frame, layers }: Params) {
  const map = useMap();
  const paramsRef = useRef<Params>({ frame, layers });
  const refreshRef = useRef<(() => void) | null>(null);
  paramsRef.current = { frame, layers };

  useEffect(() => {
    const pane = map.getPane(PANE) ?? map.createPane(PANE);
    pane.style.zIndex = '410';
    pane.style.pointerEvents = 'none';
    const canvases = [0, 1, 2].map(() => {
      const canvas = L.DomUtil.create('canvas', '', pane);
      canvas.style.position = 'absolute';
      canvas.style.left = '0';
      canvas.style.top = '0';
      canvas.setAttribute('aria-hidden', 'true');
      return canvas;
    });
    const [fillCanvas, waveCanvas, windCanvas] = canvases;
    const fillCtx = fillCanvas.getContext('2d');
    if (!fillCtx) return;
    const low = document.createElement('canvas');
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    // Slow, soft, long strokes read as moving water; wind stays fast and white.
    const waves = new Flow(waveCanvas, {
      maxCount: 1000, areaPerParticle: 1500, stroke: 'rgba(160,215,215,0.28)', lineWidth: 1.5, fade: 0.04, minLife: 90, maxLife: 180,
    });
    const wind = new Flow(windCanvas, {
      maxCount: 1800, areaPerParticle: 1400, stroke: 'rgba(235,242,255,0.6)', lineWidth: 1.3, fade: 0.08, minLife: 40, maxLife: 100,
    });
    const flows = [waves, wind];

    let width = 0;
    let height = 0;
    let frameId = 0;
    let moving = false;
    const color = [0, 0, 0, 0];

    const windSampler: FlowSampler = (lat, lng, out) => {
      const { frame: f } = paramsRef.current;
      if (!f.u || !f.v) return false;
      const u = sampleField(f.u, lat, lng);
      const v = sampleField(f.v, lat, lng);
      out[0] = (u === u ? u : 0) * WIND_PX_PER_MS;
      out[1] = -(v === v ? v : 0) * WIND_PX_PER_MS; // screen y grows downward
      return true;
    };
    const waveSampler: FlowSampler = (lat, lng, out) => {
      const { frame: f } = paramsRef.current;
      if (!f.wave || !f.wu || !f.wv) return false;
      const h = sampleField(f.wave, lat, lng, 0.1);
      const u = sampleField(f.wu, lat, lng, 0.1);
      const v = sampleField(f.wv, lat, lng, 0.1);
      if (h !== h || u !== u || v !== v) return false; // no marine data here
      const norm = Math.hypot(u, v) || 1;
      const speed = 0.55 + 0.4 * Math.min(h, 3); // taller swell moves faster
      out[0] = (u / norm) * speed;
      out[1] = -(v / norm) * speed;
      return true;
    };

    // Pixel-exact land mask for the current view (half resolution); waves are kept off it.
    let landMask = new Uint8Array(0);
    let maskWidth = 0;
    const isLand = (x: number, y: number) => {
      const mx = Math.floor(x / 2);
      const my = Math.floor(y / 2);
      return mx >= 0 && my >= 0 && mx < maskWidth && landMask[my * maskWidth + mx] === 1;
    };
    const buildLandMask = () => {
      maskWidth = Math.ceil(width / 2);
      const maskHeight = Math.ceil(height / 2);
      if (maskWidth === 0 || maskHeight === 0) { landMask = new Uint8Array(0); return; }
      const canvas = document.createElement('canvas');
      canvas.width = maskWidth;
      canvas.height = maskHeight;
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      if (!ctx) { landMask = new Uint8Array(0); return; }
      ctx.fillStyle = '#000';
      for (const ring of CYPRUS_LAND_RINGS) {
        ctx.beginPath();
        for (let i = 0; i < ring.length; i += 2) {
          const point = map.latLngToContainerPoint([ring[i + 1], ring[i]]);
          if (i === 0) ctx.moveTo(point.x / 2, point.y / 2); else ctx.lineTo(point.x / 2, point.y / 2);
        }
        ctx.closePath();
        ctx.fill();
      }
      const data = ctx.getImageData(0, 0, maskWidth, maskHeight).data;
      landMask = new Uint8Array(maskWidth * maskHeight);
      for (let i = 0; i < landMask.length; i++) landMask[i] = data[i * 4 + 3] > 127 ? 1 : 0;
    };
    waves.blocked = isLand;

    const place = () => {
      const origin = map.containerPointToLayerPoint([0, 0]);
      for (const canvas of canvases) L.DomUtil.setPosition(canvas, origin);
    };

    const resize = () => {
      const size = map.getSize();
      width = size.x;
      height = size.y;
      fillCanvas.width = width;
      fillCanvas.height = height;
      for (const flow of flows) flow.resize(width, height);
    };

    // Composite waves tint → dust → rain into one low-res image, then upscale smoothly.
    const drawFill = () => {
      const { frame: f, layers: on } = paramsRef.current;
      fillCtx.clearRect(0, 0, width, height);
      const stack: Array<{ arr: Float32Array; stops: readonly Stop[]; seaOnly?: boolean }> = [];
      if (on.waves && f.wave) stack.push({ arr: f.wave, stops: WAVE_STOPS, seaOnly: true });
      if (on.dust && f.dust) stack.push({ arr: f.dust, stops: DUST_STOPS });
      if (on.rain && f.precip) stack.push({ arr: f.precip, stops: RAIN_STOPS });
      if (stack.length === 0) return;
      const lw = Math.ceil(width / FILL_CELL) + 1;
      const lh = Math.ceil(height / FILL_CELL) + 1;
      low.width = lw;
      low.height = lh;
      const lowCtx = low.getContext('2d');
      if (!lowCtx) return;
      const image = lowCtx.createImageData(lw, lh);
      for (let y = 0; y < lh; y++) {
        for (let x = 0; x < lw; x++) {
          const ll = map.containerPointToLatLng([x * FILL_CELL, y * FILL_CELL]);
          let r = 0;
          let g = 0;
          let b = 0;
          let a = 0;
          for (const layer of stack) {
            if (layer.seaOnly && isLand(x * FILL_CELL, y * FILL_CELL)) continue;
            const value = sampleField(layer.arr, ll.lat, ll.lng, layer.seaOnly ? 0.1 : 0.5);
            if (value !== value) continue;
            ramp(layer.stops, value, color);
            const sa = color[3];
            if (sa <= 0.003) continue;
            const outA = sa + a * (1 - sa);
            r = (color[0] * sa + r * a * (1 - sa)) / outA;
            g = (color[1] * sa + g * a * (1 - sa)) / outA;
            b = (color[2] * sa + b * a * (1 - sa)) / outA;
            a = outA;
          }
          const o = (y * lw + x) * 4;
          image.data[o] = r;
          image.data[o + 1] = g;
          image.data[o + 2] = b;
          image.data[o + 3] = a * 255;
        }
      }
      lowCtx.putImageData(image, 0, 0);
      fillCtx.imageSmoothingEnabled = true;
      fillCtx.imageSmoothingQuality = 'high';
      fillCtx.drawImage(low, 0, 0, lw * FILL_CELL, lh * FILL_CELL);
    };

    const loop = () => {
      frameId = 0;
      if (moving) return;
      let any = false;
      for (const flow of flows) {
        if (!flow.active) continue;
        flow.step(true);
        any = true;
      }
      if (any) frameId = requestAnimationFrame(loop);
    };

    const refresh = () => {
      cancelAnimationFrame(frameId);
      frameId = 0;
      resize();
      if (width === 0 || height === 0) return; // map hidden or being torn down
      place();
      for (const flow of flows) flow.clear();
      buildLandMask();
      drawFill();
      const { layers: on } = paramsRef.current;
      waves.active = on.waves && waves.build(map, waveSampler);
      wind.active = on.wind && wind.build(map, windSampler);
      if (!waves.active && !wind.active) return;
      if (reduceMotion) {
        for (let i = 0; i < 40; i++) for (const flow of flows) if (flow.active) flow.step(false);
      } else {
        frameId = requestAnimationFrame(loop);
      }
    };
    refreshRef.current = refresh;

    const hide = () => {
      moving = true;
      cancelAnimationFrame(frameId);
      frameId = 0;
      for (const flow of flows) flow.clear();
    };
    const zoomHide = () => { hide(); fillCanvas.style.visibility = 'hidden'; };
    const show = () => { moving = false; fillCanvas.style.visibility = ''; refresh(); };

    map.on('movestart', hide);
    map.on('zoomstart', zoomHide);
    map.on('moveend zoomend resize', show);
    refresh();

    return () => {
      map.off('movestart', hide);
      map.off('zoomstart', zoomHide);
      map.off('moveend zoomend resize', show);
      cancelAnimationFrame(frameId);
      refreshRef.current = null;
      for (const canvas of canvases) canvas.remove();
    };
  }, [map]);

  useEffect(() => { refreshRef.current?.(); }, [frame, layers]);

  return null;
}
