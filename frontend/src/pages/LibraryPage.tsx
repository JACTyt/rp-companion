import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type RecentSession, type ScenarioSummary } from "../api";
import { useApp } from "../app-context";
import { ImportDialog } from "../components/ImportDialog";
import { Spinner } from "../components/ui";
import { tagLabel, useI18n } from "../i18n";

const FANFIC = "fan-fiction";

export function LibraryPage() {
  const { t, lang } = useI18n();
  const { settings } = useApp();
  const navigate = useNavigate();
  const [items, setItems] = useState<ScenarioSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [query, setQuery] = useState("");
  const [genre, setGenre] = useState<string | null>(null);
  const [latest, setLatest] = useState<RecentSession | null>(null);

  useEffect(() => {
    api.recentSessions().then((r) => setLatest(r[0] ?? null)).catch(() => {});
  }, []);

  const load = useCallback(
    () =>
      api
        .scenarios(lang)
        .then(setItems)
        .catch((e) => setError(String(e.message ?? e))),
    [lang],
  );
  useEffect(() => {
    load();
  }, [load]);

  // Refresh while portraits are being painted.
  const anyPending = items?.some((s) => s.portrait_pending) ?? false;
  useEffect(() => {
    if (!anyPending) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [anyPending, load]);

  // Genres ordered by how many stories use them; franchise tags of fan fiction stay out of the chips.
  const genres = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of items ?? []) {
      const fanfic = s.tags.includes(FANFIC);
      s.tags.forEach((tag, i) => {
        if (fanfic && i === s.tags.length - 1 && tag !== FANFIC) return;
        counts.set(tag, (counts.get(tag) ?? 0) + 1);
      });
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([tag]) => tag);
  }, [items]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (items ?? []).filter(
      (s) =>
        (!genre || s.tags.includes(genre)) &&
        (!q || s.name.toLowerCase().includes(q) || s.tagline.toLowerCase().includes(q) || s.tags.some((x) => x.includes(q))),
    );
  }, [items, query, genre]);

  return (
    <div className="page library">
      {latest && (
        <Link to={`/play/${latest.id}`} className="resume" data-mood={latest.mood}>
          {latest.portrait_url && <img className="resume-bg" src={latest.portrait_url} alt="" aria-hidden />}
          {latest.portrait_url && <img className="resume-face" src={latest.portrait_url} alt="" />}
          <span className="resume-text">
            <span className="resume-name">{latest.character_name}</span>
            <span className="resume-line">
              {latest.last_role === "user" && <b>{latest.player_name}: </b>}
              {latest.last_message.replace(/\*/g, "")}
            </span>
            <span className="btn primary resume-go">{t("lib.continue")}</span>
          </span>
        </Link>
      )}
      <div className="library-head">
        <div>
          <h1>{t("lib.title")}</h1>
          <p className="muted">{t("lib.subtitle")}</p>
        </div>
        <button className="btn ghost" onClick={() => setImporting(true)}>
          {t("lib.import")}
        </button>
      </div>

      <div className="filters">
        <input
          className="input search"
          type="search"
          placeholder={t("lib.search")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label={t("lib.search")}
        />
        <div className="chips" role="group">
          <button className={`chip-filter ${genre === null ? "on" : ""}`} onClick={() => setGenre(null)} aria-pressed={genre === null}>
            {t("lib.all")}
          </button>
          {genres.map((g) => (
            <button key={g} className={`chip-filter ${genre === g ? "on" : ""}`} onClick={() => setGenre(genre === g ? null : g)} aria-pressed={genre === g}>
              {tagLabel(lang, g)}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="error">{error}</p>}
      {!items && !error && <Spinner />}
      {items?.length === 0 && <p className="muted">{t("lib.empty")}</p>}
      {items && items.length > 0 && visible.length === 0 && <p className="muted">{t("lib.noMatch")}</p>}

      <div className="gallery">
        {visible.map((s) => {
          const locked = s.content_rating === "nsfw" && !settings?.nsfw;
          const fanfic = s.tags.includes(FANFIC);
          return (
            <article key={s.id} className="char-card">
              <Link to={`/scenario/${encodeURIComponent(s.id)}`} className="char-link">
                <div className="char-art">
                  {s.portrait_url ? (
                    <img src={s.portrait_url} alt="" loading="lazy" />
                  ) : (
                    <span className="char-initial" aria-hidden>{s.name.slice(0, 1)}</span>
                  )}
                  {s.portrait_pending && <span className="char-pending"><Spinner /></span>}
                </div>
                <div className="char-info">
                  <h3 className="char-name">{s.name}</h3>
                  <p className="char-tagline">{s.tagline}</p>
                  <p className="char-tags">
                    {s.tags.filter((x) => x !== FANFIC).slice(0, 3).map((x) => tagLabel(lang, x)).join(", ")}
                  </p>
                </div>
              </Link>
              <div className="char-badges">
                {fanfic && <span className="badge fanfic">{t("lib.fanfic")}</span>}
                {s.content_rating === "nsfw" && <span className="badge adult">18+</span>}
                {locked && <span className="badge">🔒</span>}
              </div>
              {s.last_session_id && !locked && (
                <button className="char-continue" onClick={() => navigate(`/play/${s.last_session_id}`)}>
                  {t("lib.continue")}
                </button>
              )}
            </article>
          );
        })}
      </div>

      {importing && (
        <ImportDialog
          onClose={() => setImporting(false)}
          onImported={(s) => {
            setImporting(false);
            navigate(`/scenario/${encodeURIComponent(s.id)}`);
          }}
        />
      )}
    </div>
  );
}
