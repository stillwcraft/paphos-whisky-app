import { useEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { eventMediaKind } from '@/storyPresets.ts';

const CARD_HEIGHT = 'h-[calc(100dvh-7rem)] min-h-[24rem]';

function storySrc(url: string, language: string): string {
  const resolved = new URL(url, window.location.origin);
  resolved.searchParams.set('lang', language.slice(0, 2));
  return resolved.toString();
}

// Same-origin stories (bundled in /stories) may use localStorage; external pages stay fully sandboxed.
function sandboxFor(url: string): string {
  const sameOrigin = new URL(url, window.location.origin).origin === window.location.origin;
  return sameOrigin ? 'allow-scripts allow-same-origin' : 'allow-scripts';
}

function StoryFrame({ url, interactive, title }: { url: string; interactive: boolean; title: string }) {
  const { i18n } = useTranslation();
  return (
    <iframe
      className="h-full w-full border-0 bg-[#0f0c08]"
      loading="lazy"
      referrerPolicy="no-referrer"
      sandbox={sandboxFor(url)}
      src={storySrc(url, i18n.language)}
      style={interactive ? undefined : { pointerEvents: 'none' }}
      tabIndex={interactive ? 0 : -1}
      title={title}
    />
  );
}

/** Fullscreen viewer for a story, video or GIF. Used by the card and by deep links. */
export function StoryViewer({ title, mediaUrl, onClose }: { title: string; mediaUrl: string; onClose: () => void }) {
  const { t } = useTranslation();
  const kind = eventMediaKind(mediaUrl);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  return createPortal(
    <div className="fixed inset-0 z-[60] bg-[#0f0c08]" role="dialog" aria-modal="true" aria-label={title}>
      {kind === 'html' && <StoryFrame interactive title={title} url={mediaUrl} />}
      {kind === 'video' && (
        <video aria-label={title} autoPlay className="h-full w-full object-contain" controls loop playsInline src={mediaUrl} />
      )}
      {(kind === 'gif' || kind === 'image') && (
        <img alt={title} className="h-full w-full object-contain" src={mediaUrl} />
      )}
      <button
        aria-label={t('event.close_panel')}
        className="absolute right-3 top-[calc(0.75rem+env(safe-area-inset-top))] flex h-10 w-10 items-center justify-center rounded-full bg-black/55 text-xl text-white backdrop-blur-sm"
        onClick={onClose}
        type="button"
      >
        ✕
      </button>
    </div>,
    document.body,
  );
}

/** Event card that shows a story (interactive HTML page), a video or a GIF instead of the usual photo gallery. */
export function EventMediaCard({
  title,
  mediaUrl,
  timelineRootRef,
  isFocused,
}: {
  isFocused: boolean;
  title: string;
  mediaUrl: string;
  timelineRootRef: RefObject<HTMLDivElement>;
}) {
  const { t } = useTranslation();
  const cardRef = useRef<HTMLElement>(null);
  const [isVisible, setIsVisible] = useState(false);
  const [isOpen, setIsOpen] = useState(false);
  const [showControls, setShowControls] = useState(false);
  // Bumped every time the card gains focus so GIFs and stories remount and start from the beginning.
  const [restartKey, setRestartKey] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const kind = eventMediaKind(mediaUrl);

  useEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    const observer = new IntersectionObserver(
      ([entry]) => setIsVisible(entry.isIntersecting),
      { root: timelineRootRef.current, rootMargin: '50% 0px', threshold: 0 },
    );
    observer.observe(card);
    return () => observer.disconnect();
  }, [timelineRootRef]);

  useEffect(() => {
    const video = videoRef.current;
    if (isFocused) {
      setRestartKey((current) => current + 1);
      if (video) {
        video.currentTime = 0;
        void video.play().catch(() => undefined);
      }
    } else {
      video?.pause();
      setShowControls(false);
    }
  }, [isFocused]);

  return (
    <article ref={cardRef} className={`${CARD_HEIGHT} relative w-full overflow-hidden rounded-2xl bg-[#0f0c08] shadow-xl shadow-black/20`}>
      {isVisible && kind === 'video' && (
        <video
          ref={videoRef}
          aria-label={title}
          autoPlay={isFocused}
          className="h-full w-full object-cover"
          controls={showControls}
          loop
          muted
          onClick={() => setShowControls(true)}
          playsInline
          preload="metadata"
          src={mediaUrl}
        />
      )}
      {isVisible && (kind === 'gif' || kind === 'image') && (
        <img key={restartKey} alt={title} className="h-full w-full object-cover" decoding="async" src={mediaUrl} />
      )}
      {/* The preview is unmounted while the fullscreen copy plays, so two animated pages never render at once. */}
      {isVisible && !isOpen && kind === 'html' && (
        <>
          {/* Preview is non-interactive so vertical swipes keep scrolling the timeline. */}
          <StoryFrame key={restartKey} interactive={false} title={title} url={mediaUrl} />
          <button
            aria-label={t('event.open_story')}
            className="absolute inset-0 z-10 flex items-end justify-center pb-5"
            onClick={() => setIsOpen(true)}
            type="button"
          >
            <span className="rounded-full bg-black/55 px-4 py-2 text-sm font-semibold text-[#E9C795] backdrop-blur-sm">
              ▶ {t('event.open_story')}
            </span>
          </button>
        </>
      )}
      {isOpen && <StoryViewer mediaUrl={mediaUrl} onClose={() => setIsOpen(false)} title={title} />}
    </article>
  );
}
