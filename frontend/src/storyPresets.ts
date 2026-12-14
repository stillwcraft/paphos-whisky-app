// Interactive HTML stories bundled with the app (served from frontend/public/stories).
export const STORY_PRESETS = [
  { label: 'Итоги года 2026', url: '/stories/year-2026/index.html' },
] as const;

export type EventMediaKind = 'html' | 'video' | 'gif' | 'image';

export function eventMediaKind(url: string): EventMediaKind {
  const path = url.split(/[?#]/)[0].toLowerCase();
  if (/\.(mp4|webm|mov|m4v|ogv)$/.test(path)) return 'video';
  if (path.endsWith('.gif')) return 'gif';
  if (/\.(png|jpe?g|webp|avif)$/.test(path)) return 'image';
  return 'html';
}

export function storyLabel(url: string): string {
  return STORY_PRESETS.find((preset) => preset.url === url)?.label
    ?? decodeURIComponent(url.split(/[?#]/)[0].split('/').filter(Boolean).pop() ?? 'Story');
}
