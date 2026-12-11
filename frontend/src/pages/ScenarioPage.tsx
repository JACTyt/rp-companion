import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, type GalleryImage, type ScenarioDetail, type StoryField } from "../api";
import { useApp } from "../app-context";
import { AutoTextarea, ConfirmDialog, RichText, Spinner } from "../components/ui";
import { LANGUAGE_NAMES, tagLabel, useI18n } from "../i18n";

type Tab = "story" | "saves" | "gallery";

export function ScenarioPage() {
  const { id = "" } = useParams();
  const { t, lang } = useI18n();
  const { settings } = useApp();
  const navigate = useNavigate();
  const [sc, setSc] = useState<ScenarioDetail | null>(null);
  const [gallery, setGallery] = useState<GalleryImage[]>([]);
  const [tab, setTab] = useState<Tab>("story");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ text: string; action: () => Promise<void> } | null>(null);
  const [viewing, setViewing] = useState<GalleryImage | null>(null);
  const [draft, setDraft] = useState<Record<StoryField, string> | null>(null);

  const load = useCallback(
    () =>
      Promise.all([api.scenario(id, lang), api.gallery(id)]).then(([s, g]) => {
        setSc(s);
        setGallery(g);
        setName((n) => n || s.player_role.default_name);
      }),
    [id, lang],
  );

  useEffect(() => {
    setName("");
    setTab("story");
    setDraft(null);
    load().catch((e) => setError(String(e.message ?? e)));
  }, [load]);

  useEffect(() => {
    if (!sc?.portrait_pending) return;
    const timer = setInterval(() => load().catch(() => {}), 4000);
    return () => clearInterval(timer);
  }, [sc?.portrait_pending, load]);

  if (error && !sc) return <div className="page"><p className="error">{error}</p></div>;
  if (!sc) return <div className="page"><Spinner /></div>;

  const locked = sc.content_rating === "nsfw" && !settings?.nsfw;
  const fill = (s: string) => s.replace(/\{\{user\}\}/gi, name || sc.player_role.default_name).replace(/\{\{char\}\}/gi, sc.name);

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

  const storyFields = (): Record<StoryField, string> => ({
    name: sc.name, tagline: sc.tagline, scenario: sc.scenario, description: sc.description,
    personality: sc.personality, first_mes: sc.first_mes, player_role_summary: sc.player_role.summary,
  });

  const saveStory = async () => {
    if (!draft) return;
    const before = storyFields();
    const changed = Object.fromEntries(Object.entries(draft).filter(([k, v]) => v !== before[k as StoryField]));
    setBusy(true);
    setError(null);
    try {
      if (Object.keys(changed).length) await api.editScenario(sc.id, lang, changed);
      await load();
      setDraft(null);
    } catch (e) {
      setError(e instanceof ApiError ? `${e.message}${e.data?.matches ? `: ${(e.data.matches as string[]).join(", ")}` : ""}` : String(e));
    } finally {
      setBusy(false);
    }
  };

  const tabs: { key: Tab; label: string; count?: number }[] = [
    { key: "story", label: t("sc.tabStory") },
    { key: "saves", label: t("sc.tabSaves"), count: sc.sessions.length },
    { key: "gallery", label: t("sc.tabGallery"), count: gallery.length },
  ];

  return (
    <div className="page story">
      {sc.portrait_url && (
        <div className="story-backdrop" aria-hidden>
          <img src={sc.portrait_url} alt="" />
        </div>
      )}
      <Link to="/" className="back">{t("sc.back")}</Link>

      <div className="story-hero">
        <figure className="story-portrait">
          {sc.portrait_url ? <img src={sc.portrait_url} alt={sc.name} /> : <span className="char-initial" aria-hidden>{sc.name.slice(0, 1)}</span>}
          {sc.portrait_pending && <span className="char-pending"><Spinner /></span>}
          <button
            className="btn ghost sm story-repaint"
            disabled={sc.portrait_pending}
            onClick={() => api.regeneratePortrait(sc.id).then(load).catch((e) => setError(e.message))}
          >
            {sc.portrait_pending ? t("sc.portraitPending") : t("sc.regenPortrait")}
          </button>
        </figure>

        <div className="story-body">
          <h1 className="story-name">{sc.name}</h1>
          <p className="story-tagline">{sc.tagline}</p>
          <p className="story-meta">
            <span className="badge">{t("sc.ageBadge", { age: sc.age })}</span>
            {sc.content_rating === "nsfw" && <span className="badge adult">18+</span>}
            {sc.edited && <span className="badge">{t("sc.edited")}</span>}
            {sc.tags.map((x) => (
              <span key={x} className="badge subtle">{tagLabel(lang, x)}</span>
            ))}
          </p>

          <div className="tabs" role="tablist">
            {tabs.map((x) => (
              <button key={x.key} role="tab" aria-selected={tab === x.key} className={tab === x.key ? "on" : ""} onClick={() => setTab(x.key)}>
                {x.label}
                {x.count ? <span className="count">{x.count}</span> : null}
              </button>
            ))}
          </div>

          {error && <p className="error">{error}</p>}

          {tab === "story" && draft && (
            <div className="tab-panel story-edit" role="tabpanel">
              <p className="muted small">{t("sc.editHint", { lang: LANGUAGE_NAMES[lang] })}</p>
              {(
                [
                  ["name", t("sc.fName"), 1],
                  ["tagline", t("sc.fTagline"), 2],
                  ["scenario", t("sc.background"), 8],
                  ["description", t("sc.character"), 8],
                  ["personality", t("setup.personality"), 3],
                  ["first_mes", t("sc.opening"), 6],
                  ["player_role_summary", t("sc.yourRole"), 3],
                ] as [StoryField, string, number][]
              ).map(([key, label, rows]) => (
                <label key={key} className="field">
                  <span>{label}</span>
                  {rows === 1 ? (
                    <input className="input" value={draft[key]} maxLength={80} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
                  ) : (
                    <AutoTextarea className="input" rows={rows} value={draft[key]} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
                  )}
                </label>
              ))}
              <div className="row end">
                <button className="btn ghost" onClick={() => setDraft(null)} disabled={busy}>
                  {t("common.cancel")}
                </button>
                <button className="btn primary" onClick={saveStory} disabled={busy || !draft.name.trim()}>
                  {busy ? <Spinner /> : t("sc.save")}
                </button>
              </div>
            </div>
          )}

          {tab === "story" && !draft && (
            <div className="tab-panel" role="tabpanel">
              <section className="story-prose">
                <h2>{t("sc.background")}</h2>
                <RichText text={fill(sc.scenario)} />
              </section>
              <section className="story-prose">
                <h2>{t("sc.character")}</h2>
                <RichText text={fill(sc.description)} />
              </section>
              {sc.first_mes && (
                <section className="story-prose">
                  <h2>{t("sc.opening")}</h2>
                  <blockquote className="opening">
                    <RichText text={fill(sc.first_mes)} />
                  </blockquote>
                </section>
              )}
              <section className="start-box">
                <h2>{t("sc.yourRole")}</h2>
                {sc.player_role.summary && <p>{fill(sc.player_role.summary)}</p>}
                <div className="start-row">
                  <label className="field grow">
                    <span>{t("sc.yourName")}</span>
                    <input className="input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
                  </label>
                  <button className="btn primary lg" onClick={start} disabled={busy || locked || !name.trim()}>
                    {busy ? <Spinner /> : sc.sessions.length ? t("sc.newGame") : t("sc.start")}
                  </button>
                </div>
                {locked && <p className="muted small">🔒 {t("lib.locked")}</p>}
              </section>
              <div className="row story-tools">
                <button className="btn ghost sm" onClick={() => setDraft(storyFields())}>
                  {t("sc.edit")}
                </button>
                {sc.bundled && sc.edited && (
                  <button
                    className="btn ghost sm"
                    onClick={() => setConfirm({ text: t("sc.restoreConfirm"), action: async () => { await api.restoreScenario(sc.id, lang); await load(); } })}
                  >
                    {t("sc.restore")}
                  </button>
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
          )}

          {tab === "saves" && (
            <div className="tab-panel" role="tabpanel">
              {sc.sessions.length === 0 && <p className="muted">{t("sc.noSaves")}</p>}
              <ul className="saves">
                {sc.sessions.map((s) => (
                  <li key={s.id}>
                    <div className="save-info">
                      <strong>{s.player_name}</strong>
                      <span className="muted small">
                        {t("sc.messages", { n: s.messages })}, {new Date(s.updated_at).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" })}
                      </span>
                      <span className="mood-tag" data-mood={s.mood}><i className="mood-dot" aria-hidden />{t(`mood.${s.mood}`)}</span>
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
                        <svg viewBox="0 0 24 24" aria-hidden><path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13" /></svg>
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {tab === "gallery" && (
            <div className="tab-panel" role="tabpanel">
              {gallery.length === 0 && <p className="muted">{t("sc.galleryEmpty")}</p>}
              {gallery.length > 0 && (
                <Link to={`/gallery/${encodeURIComponent(sc.id)}`} className="btn ghost sm gal-open">
                  {t("nav.gallery")} · {gallery.length}
                </Link>
              )}
              <div className="story-gallery">
                {gallery.map((g) => (
                  <button key={g.id} className={`thumb ${g.kind}`} onClick={() => setViewing(g)}>
                    <img src={g.url ?? ""} alt="" loading="lazy" className={g.blurred ? "blurred" : ""} />
                    {g.is_reference && <span className="badge thumb-badge">{t("sc.isPortrait")}</span>}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {viewing && (
        <div className="lightbox" role="dialog" aria-modal="true" onClick={() => setViewing(null)}>
          <img src={viewing.url ?? ""} alt="" />
          {!viewing.is_reference && !viewing.blurred && (
            <button
              className="btn primary lightbox-action"
              onClick={async (e) => {
                e.stopPropagation();
                await api.setReference(sc.id, viewing.id).catch((err) => setError(err.message));
                setViewing(null);
                await load();
              }}
            >
              {t("sc.setPortrait")}
            </button>
          )}
        </div>
      )}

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
