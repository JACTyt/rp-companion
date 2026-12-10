import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, type ScenarioDetail } from "../api";
import { useApp } from "../app-context";
import { ConfirmDialog, Portrait, RichText, Spinner } from "../components/ui";
import { useI18n } from "../i18n";

export function ScenarioPage() {
  const { id = "" } = useParams();
  const { t, lang } = useI18n();
  const { settings } = useApp();
  const navigate = useNavigate();
  const [sc, setSc] = useState<ScenarioDetail | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ text: string; action: () => Promise<void> } | null>(null);

  const load = useCallback(() => api.scenario(id, lang).then((s) => {
    setSc(s);
    setName((n) => n || s.player_role.default_name);
  }), [id, lang]);

  useEffect(() => {
    setName("");
    load().catch((e) => setError(String(e.message ?? e)));
  }, [load]);

  useEffect(() => {
    if (!sc?.portrait_pending) return;
    const timer = setInterval(() => load().catch(() => {}), 4000);
    return () => clearInterval(timer);
  }, [sc?.portrait_pending, load]);

  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!sc) return <div className="page"><Spinner /></div>;

  const locked = sc.content_rating === "nsfw" && !settings?.nsfw;

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const game = await api.startSession(sc.id, name.trim(), lang);
      navigate(`/play/${game.id}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <div className="page scenario-page">
      <Link to="/" className="back">← {t("sc.back")}</Link>
      <div className="scenario-layout">
        <div className="scenario-side">
          <Portrait url={sc.portrait_url} name={sc.name} pending={sc.portrait_pending} size="lg" />
          <button
            className="btn ghost sm"
            disabled={sc.portrait_pending}
            onClick={() => api.regeneratePortrait(sc.id).then(load).catch((e) => setError(e.message))}
          >
            {sc.portrait_pending ? t("sc.portraitPending") : `↻ ${t("sc.regenPortrait")}`}
          </button>
        </div>
        <div className="scenario-main">
          <div className="card-title">
            <h1>{sc.name}</h1>
            <span className="badge">{t("sc.ageBadge", { age: sc.age })}</span>
            {sc.content_rating === "nsfw" && <span className="badge adult">18+</span>}
          </div>
          <p className="tagline lg">{sc.tagline}</p>

          <section>
            <h2>{t("sc.background")}</h2>
            <RichText text={sc.scenario.replace(/\{\{user\}\}/gi, name || sc.player_role.default_name).replace(/\{\{char\}\}/gi, sc.name)} />
          </section>
          <section>
            <h2>{t("sc.character")}</h2>
            <RichText text={sc.description} />
          </section>
          <section>
            <h2>{t("sc.yourRole")}</h2>
            {sc.player_role.summary && <p>{sc.player_role.summary}</p>}
            <div className="start-row">
              <label className="field grow">
                <span>{t("sc.yourName")}</span>
                <input className="input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
              </label>
              <button className="btn primary lg" onClick={start} disabled={busy || locked || !name.trim()}>
                {busy ? <Spinner /> : t("sc.start")}
              </button>
            </div>
            {locked && <p className="muted small">🔒 {t("lib.locked")}</p>}
          </section>

          {sc.sessions.length > 0 && (
            <section>
              <h2>{t("sc.saves")}</h2>
              <ul className="saves">
                {sc.sessions.map((s) => (
                  <li key={s.id}>
                    <div>
                      <strong>{s.player_name}</strong>
                      <span className="muted small">
                        {" · "}
                        {sc.beats_total
                          ? s.beat_index < sc.beats_total
                            ? t("sc.chapterOf", { i: s.beat_index + 1, n: sc.beats_total })
                            : t("sc.freePlay")
                          : ""}
                        {" · "}
                        {t("sc.messages", { n: s.messages })} · {new Date(s.updated_at).toLocaleString(lang)}
                      </span>
                    </div>
                    <div className="row">
                      <button className="btn primary sm" onClick={() => navigate(`/play/${s.id}`)}>
                        {t("sc.continue")}
                      </button>
                      <button
                        className="icon-btn"
                        aria-label={t("common.delete")}
                        onClick={() => setConfirm({ text: t("sc.deleteSave"), action: async () => { await api.deleteSession(s.id); await load(); } })}
                      >
                        🗑
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {sc.beats.length > 0 && (
            <details className="chapters">
              <summary>{t("sc.chapters")}</summary>
              <ol>
                {sc.beats.map((b, i) => (
                  <li key={i}>{b.goal}</li>
                ))}
              </ol>
            </details>
          )}

          {!sc.bundled && (
            <button
              className="btn danger ghost sm"
              onClick={() => setConfirm({ text: t("sc.deleteScenarioConfirm"), action: async () => { await api.deleteScenario(sc.id); navigate("/"); } })}
            >
              {t("sc.deleteScenario")}
            </button>
          )}
        </div>
      </div>
      {confirm && (
        <ConfirmDialog
          danger
          text={confirm.text}
          onCancel={() => setConfirm(null)}
          onConfirm={async () => {
            const c = confirm;
            setConfirm(null);
            await c.action().catch((e) => setError(e.message));
          }}
        />
      )}
    </div>
  );
}
