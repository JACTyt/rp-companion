import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type ScenarioSummary } from "../api";
import { useApp } from "../app-context";
import { ImportDialog } from "../components/ImportDialog";
import { Portrait, Spinner } from "../components/ui";
import { useI18n } from "../i18n";

export function LibraryPage() {
  const { t, lang } = useI18n();
  const { settings } = useApp();
  const navigate = useNavigate();
  const [items, setItems] = useState<ScenarioSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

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

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{t("lib.title")}</h1>
          <p className="muted">{t("lib.subtitle")}</p>
        </div>
        <button className="btn ghost" onClick={() => setImporting(true)}>
          ＋ {t("lib.import")}
        </button>
      </div>
      {error && <p className="error">{error}</p>}
      {!items && !error && <Spinner />}
      {items?.length === 0 && <p className="muted">{t("lib.empty")}</p>}
      <div className="grid">
        {items?.map((s) => {
          const locked = s.content_rating === "nsfw" && !settings?.nsfw;
          return (
            <article key={s.id} className="card">
              <Link to={`/scenario/${encodeURIComponent(s.id)}`} className="card-link">
                <Portrait url={s.portrait_url} name={s.name} pending={s.portrait_pending} size="lg" />
                <div className="card-body">
                  <div className="card-title">
                    <h3>{s.name}</h3>
                    {s.content_rating === "nsfw" && <span className="badge adult">18+</span>}
                  </div>
                  <p className="tagline">{s.tagline}</p>
                  <div className="tags">
                    {s.tags.slice(0, 3).map((tag) => (
                      <span key={tag} className="tag">
                        {tag}
                      </span>
                    ))}
                    <span className="tag subtle">{s.beats_total ? t("lib.chapters", { n: s.beats_total }) : t("lib.freeform")}</span>
                  </div>
                </div>
              </Link>
              <div className="card-foot">
                {locked ? (
                  <span className="muted small">🔒 {t("lib.locked")}</span>
                ) : s.last_session_id ? (
                  <>
                    <span className="muted small">{t("lib.saves", { n: s.saves })}</span>
                    <button className="btn primary sm" onClick={() => navigate(`/play/${s.last_session_id}`)}>
                      {t("lib.continue")}
                    </button>
                  </>
                ) : (
                  <Link className="btn primary sm" to={`/scenario/${encodeURIComponent(s.id)}`}>
                    {t("lib.open")}
                  </Link>
                )}
              </div>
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
