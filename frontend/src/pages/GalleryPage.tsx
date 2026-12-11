import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type GalleryImage, type ScenarioSummary } from "../api";
import { Spinner } from "../components/ui";
import { useI18n } from "../i18n";

/** /gallery: every character that has pictures. */
export function GalleryIndexPage() {
  const { t, lang } = useI18n();
  const [items, setItems] = useState<ScenarioSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.scenarios(lang).then(setItems).catch((e) => setError(String(e.message ?? e)));
  }, [lang]);

  const withPictures = (items ?? []).filter((s) => s.images > 0).sort((a, b) => b.images - a.images);

  return (
    <div className="page">
      <h1>{t("gal.title")}</h1>
      <p className="muted">{t("gal.subtitle")}</p>
      {error && <p className="error">{error}</p>}
      {!items && !error && <Spinner />}
      {items && withPictures.length === 0 && <p className="muted">{t("gal.empty")}</p>}
      <div className="gallery gal-index">
        {withPictures.map((s) => (
          <Link key={s.id} to={`/gallery/${encodeURIComponent(s.id)}`} className="char-card gal-card">
            <span className="char-link">
              <span className="char-art">
                {s.portrait_url ? <img src={s.portrait_url} alt="" loading="lazy" /> : <span className="char-initial">{s.name.slice(0, 1)}</span>}
              </span>
              <span className="char-info">
                <span className="char-name">{s.name}</span>
                <span className="char-tags">{t("gal.count", { n: s.images })}</span>
              </span>
            </span>
          </Link>
        ))}
      </div>
    </div>
  );
}

type Filter = "all" | "scene" | "portrait";

/** /gallery/:id: scroll through every picture of one character, and open any of them full screen. */
export function GalleryPage() {
  const { id = "" } = useParams();
  const { t, lang } = useI18n();
  const navigate = useNavigate();
  const [story, setStory] = useState<ScenarioSummary | null>(null);
  const [images, setImages] = useState<GalleryImage[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState<number | null>(null); // index into `shown`
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      Promise.all([api.scenario(id, lang), api.gallery(id)])
        .then(([s, g]) => {
          setStory(s);
          setImages(g);
        })
        .catch((e) => setError(String(e.message ?? e))),
    [id, lang],
  );
  useEffect(() => {
    setOpen(null);
    load();
  }, [load]);

  const shown = useMemo(() => (images ?? []).filter((i) => filter === "all" || i.kind === filter), [images, filter]);
  const counts = useMemo(
    () => ({
      all: images?.length ?? 0,
      scene: images?.filter((i) => i.kind === "scene").length ?? 0,
      portrait: images?.filter((i) => i.kind === "portrait").length ?? 0,
    }),
    [images],
  );

  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!story || !images) return <div className="page"><Spinner /></div>;

  return (
    <div className="page gal-page">
      <Link to="/gallery" className="back">{t("gal.back")}</Link>
      <header className="gal-head">
        <h1 className="gal-name">{story.name}</h1>
        <Link to={`/scenario/${encodeURIComponent(story.id)}`} className="btn ghost sm">
          {t("gal.story")}
        </Link>
      </header>
      <div className="chips gal-filters" role="group">
        {(["all", "scene", "portrait"] as const).map((f) => (
          <button key={f} className={`chip-filter ${filter === f ? "on" : ""}`} aria-pressed={filter === f} onClick={() => setFilter(f)}>
            {t(`gal.${f}`)} <span className="gal-n">{counts[f]}</span>
          </button>
        ))}
      </div>

      {shown.length === 0 && <p className="muted">{t("gal.empty")}</p>}
      <div className="masonry">
        {shown.map((img, i) => (
          <button key={img.id} className="masonry-item" onClick={() => setOpen(i)} aria-label={t("gal.open")}>
            <img src={img.url ?? ""} alt="" loading="lazy" className={img.blurred ? "blurred" : ""} />
            {img.is_reference && <span className="badge thumb-badge">{t("sc.isPortrait")}</span>}
          </button>
        ))}
      </div>

      {open !== null && shown[open] && (
        <Viewer
          title={story.name}
          images={shown}
          index={open}
          onIndex={setOpen}
          onClose={() => setOpen(null)}
          onSetPortrait={async (img) => {
            await api.setReference(story.id, img.id).catch((e) => setError(e.message));
            await load();
          }}
          onOpenChat={(img) => img.session_id && navigate(`/play/${img.session_id}`)}
        />
      )}
    </div>
  );
}

function Viewer(props: {
  title: string;
  images: GalleryImage[];
  index: number;
  onIndex: (i: number) => void;
  onClose: () => void;
  onSetPortrait: (img: GalleryImage) => void;
  onOpenChat: (img: GalleryImage) => void;
}) {
  const { t, lang } = useI18n();
  const { images, index, onIndex, onClose } = props;
  const img = images[index];
  const [showPrompt, setShowPrompt] = useState(false);
  const touchX = useRef<number | null>(null);
  const go = useCallback((step: number) => onIndex((index + step + images.length) % images.length), [index, images.length, onIndex]);

  // The page underneath must not scroll while the viewer is open.
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") go(1);
      else if (e.key === "ArrowLeft") go(-1);
      else if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [go, onClose]);

  // Warm the neighbours so stepping through feels instant.
  useEffect(() => {
    for (const n of [images[(index + 1) % images.length], images[(index - 1 + images.length) % images.length]]) {
      if (n?.url) new Image().src = n.url;
    }
  }, [index, images]);

  const date = new Date(img.created_at.endsWith("Z") || img.created_at.includes("+") ? img.created_at : `${img.created_at}Z`);

  const kind = img.kind === "portrait" ? t("gal.onePortrait") : img.shot ? t(`shot.${img.shot}`) : t("gal.oneScene");

  return (
    <div
      className="viewer"
      role="dialog"
      aria-modal="true"
      aria-label={props.title}
      onTouchStart={(e) => (touchX.current = e.touches[0].clientX)}
      onTouchEnd={(e) => {
        if (touchX.current === null) return;
        const dx = e.changedTouches[0].clientX - touchX.current;
        if (Math.abs(dx) > 50) go(dx < 0 ? 1 : -1);
        touchX.current = null;
      }}
    >
      <header className="viewer-top">
        <span className="viewer-title">{props.title}</span>
        <span className="viewer-count">{index + 1} / {images.length}</span>
        <button className="icon-btn viewer-close" onClick={onClose} aria-label={t("common.close")}>
          <svg viewBox="0 0 24 24" aria-hidden><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </header>

      <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && onClose()}>
        <img key={img.id} src={img.url ?? ""} alt="" className={img.blurred ? "blurred" : ""} />
        {images.length > 1 && (
          <>
            <button className="viewer-nav prev" onClick={() => go(-1)} aria-label={t("gal.prev")}>
              <svg viewBox="0 0 24 24" aria-hidden><path d="M15 5l-7 7 7 7" /></svg>
            </button>
            <button className="viewer-nav next" onClick={() => go(1)} aria-label={t("gal.next")}>
              <svg viewBox="0 0 24 24" aria-hidden><path d="M9 5l7 7-7 7" /></svg>
            </button>
          </>
        )}
      </div>

      <footer className="viewer-bar">
        <div className="viewer-meta">
          <span className="viewer-kind">{kind}</span>
          <time dateTime={img.created_at}>{date.toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" })}</time>
          {img.is_reference && <span className="badge">{t("sc.isPortrait")}</span>}
        </div>
        <div className="viewer-actions">
          <button className={`chip ${showPrompt ? "on" : ""}`} aria-pressed={showPrompt} onClick={() => setShowPrompt((v) => !v)}>
            {t("img.prompt")}
          </button>
          {img.session_id && (
            <button className="chip" onClick={() => props.onOpenChat(img)}>
              {t("gal.openChat")}
            </button>
          )}
          {!img.is_reference && !img.blurred && (
            <button className="btn primary sm" onClick={() => props.onSetPortrait(img)}>
              {t("sc.setPortrait")}
            </button>
          )}
        </div>
        {showPrompt && <p className="viewer-prompt mono">{img.prompt}</p>}
      </footer>
    </div>
  );
}
