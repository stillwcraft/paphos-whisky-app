import { useMemo, useState } from 'react';
import { divIcon } from 'leaflet';
import { Marker, useMap, useMapEvents } from 'react-leaflet';
import { tempColor } from './CyprusWeatherLayer.tsx';
import { CITIES, type WeatherFrame } from './cyprusWeather.ts';

const MINOR_CITY_ZOOM = 9;

/** Temperature in °C next to the major cities, plus smaller towns and regions once zoomed in. */
export function CityTemperatures({ frame }: { frame: WeatherFrame }) {
  const map = useMap();
  const [zoom, setZoom] = useState(() => map.getZoom());
  useMapEvents({ zoomend: () => setZoom(map.getZoom()) });
  const temps = frame.cityTemp;

  const markers = useMemo(() => {
    if (!temps) return [];
    return CITIES.flatMap((city, index) => {
      const value = temps[index];
      if (value !== value) return [];
      const color = tempColor(value);
      return [{
        id: city.id,
        major: city.major,
        position: [city.lat, city.lon] as [number, number],
        icon: divIcon({
          className: '',
          iconSize: [0, 0],
          html: `<span style="position:absolute;transform:translate(-50%,-50%);white-space:nowrap;padding:1px 7px;border-radius:999px;border:1.5px solid ${color};background:rgba(20,20,23,0.88);color:#F4F4F5;font:600 13px/1.4 system-ui,sans-serif;box-shadow:0 1px 6px #0008">${Math.round(value)}°C</span>`,
        }),
      }];
    });
  }, [temps]);

  return (
    <>
      {markers.filter((marker) => marker.major || zoom >= MINOR_CITY_ZOOM).map((marker) => (
        <Marker key={marker.id} position={marker.position} icon={marker.icon} interactive={false} keyboard={false} zIndexOffset={500} />
      ))}
    </>
  );
}
