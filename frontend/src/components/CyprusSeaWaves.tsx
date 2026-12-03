import { useMemo } from 'react';
import { divIcon } from 'leaflet';
import { Marker } from 'react-leaflet';
import { useTranslation } from 'react-i18next';
import { SEA_POINTS, type WeatherFrame } from './cyprusWeather.ts';

/** Wave height in metres at offshore points near the main towns and in open sea. */
export function SeaWaveHeights({ frame }: { frame: WeatherFrame }) {
  const { t } = useTranslation();
  const heights = frame.seaWave;
  const unit = t('cyprus_map.weather_unit_m');

  const markers = useMemo(() => {
    if (!heights) return [];
    return SEA_POINTS.flatMap((point, index) => {
      const value = heights[index];
      if (value !== value) return [];
      return [{
        id: point.id,
        position: [point.lat, point.lon] as [number, number],
        icon: divIcon({
          className: '',
          iconSize: [0, 0],
          html: `<span style="position:absolute;transform:translate(-50%,-50%);white-space:nowrap;padding:1px 7px;border-radius:999px;border:1.5px solid rgba(120,215,215,0.9);background:rgba(20,32,36,0.88);color:#DFF7F5;font:600 12px/1.4 system-ui,sans-serif;box-shadow:0 1px 6px #0008">≈ ${value.toFixed(1)} ${unit}</span>`,
        }),
      }];
    });
  }, [heights, unit]);

  return (
    <>
      {markers.map((marker) => (
        <Marker key={marker.id} position={marker.position} icon={marker.icon} interactive={false} keyboard={false} zIndexOffset={400} />
      ))}
    </>
  );
}
