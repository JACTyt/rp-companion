import { useEffect, useState } from "react";
import { api, ApiError, type Lang, type Settings } from "../api";
import { useApp } from "../app-context";
import { Modal, Spinner, Toggle } from "../components/ui";
import { LANGUAGE_NAMES, useI18n } from "../i18n";

export function SettingsPage() {
  const { t, setLang } = useI18n();
  const { settings, setSettings, health } = useApp();
  const [form, setForm] = useState<Settings | null>(settings);
  const [models, setModels] = useState<string[]>([]);
  const [askAdult, setAskAdult] = useState(false);
  const [status, setStatus] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setForm(settings), [settings]);
  useEffect(() => {
    api.models().then(setModels).catch(() => setModels([]));
  }, []);

  if (!form) return <div className="page"><Spinner /></div>;

  const patch = (p: Partial<Settings>) => setForm({ ...form, ...p });

  const save = async (extra: { confirm_adult?: boolean } = {}, override: Partial<Settings> = {}) => {
    setStatus("saving");
    setError(null);
    try {
      const next = await api.saveSettings({ ...form, ...override, ...extra });
      setSettings(next);
      setLang(next.language);
      setStatus("saved");
      setTimeout(() => setStatus("idle"), 2000);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setStatus("idle");
    }
  };

  const modelOptions = models.includes(form.llm_model) || !form.llm_model ? models : [form.llm_model, ...models];

  return (
    <div className="page narrow">
      <h1>{t("set.title")}</h1>
      <div className="settings">
        <label className="field">
          <span>{t("set.language")}</span>
          <select className="input" value={form.language} onChange={(e) => patch({ language: e.target.value as Lang })}>
            {(Object.keys(LANGUAGE_NAMES) as Lang[]).map((l) => (
              <option key={l} value={l}>
                {LANGUAGE_NAMES[l]}
              </option>
            ))}
          </select>
          <small>{t("set.languageHint")}</small>
        </label>

        <label className="field">
          <span>{t("set.model")}</span>
          {modelOptions.length ? (
            <select className="input" value={form.llm_model} onChange={(e) => patch({ llm_model: e.target.value })}>
              {modelOptions.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          ) : (
            <input className="input" value={form.llm_model} onChange={(e) => patch({ llm_model: e.target.value })} />
          )}
          <small>{t("set.modelHint")}</small>
        </label>

        <label className="field">
          <span>{t("set.style")}</span>
          <select className="input" value={form.style} onChange={(e) => patch({ style: e.target.value as Settings["style"] })}>
            <option value="auto">{t("set.styleAuto")}</option>
            <option value="realistic">{t("set.styleRealistic")}</option>
            <option value="anime">{t("set.styleAnime")}</option>
          </select>
        </label>

        <div className="two-col">
          <label className="field">
            <span>{t("set.ckptRealistic")}</span>
            <input className="input mono" value={form.checkpoint_realistic} onChange={(e) => patch({ checkpoint_realistic: e.target.value })} />
          </label>
          <label className="field">
            <span>{t("set.ckptAnime")}</span>
            <input className="input mono" value={form.checkpoint_anime} onChange={(e) => patch({ checkpoint_anime: e.target.value })} />
          </label>
        </div>

        <Toggle checked={form.auto_images} onChange={(v) => patch({ auto_images: v })} label={t("set.autoImages")} hint={t("set.autoImagesHint")} />
        <Toggle checked={form.unload_llm_for_images} onChange={(v) => patch({ unload_llm_for_images: v })} label={t("set.unload")} hint={t("set.unloadHint")} />
        <Toggle
          checked={form.nsfw}
          onChange={(v) => (v ? setAskAdult(true) : patch({ nsfw: false }))}
          label={t("set.nsfw")}
          hint={t("set.nsfwHint")}
        />

        <label className="field">
          <span>{t("set.context")}</span>
          <input
            className="input"
            type="number"
            min={2048}
            max={131072}
            step={1024}
            value={form.context_tokens}
            onChange={(e) => patch({ context_tokens: Number(e.target.value) })}
          />
        </label>

        {error && <p className="error">{error}</p>}
        <div className="row">
          <button className="btn primary" onClick={() => save()} disabled={status === "saving"}>
            {status === "saving" ? <Spinner /> : status === "saved" ? `✓ ${t("set.saved")}` : t("set.save")}
          </button>
        </div>

        {health && (
          <div className="status-box">
            <h2>{t("set.status")}</h2>
            <p>
              <span className={`dot ${health.llm.ok ? "ok" : "bad"}`} /> LLM ({health.llm.model}): {health.llm.ok ? t("set.ok") : t("set.down")}
            </p>
            <p>
              <span className={`dot ${health.comfyui.ok ? "ok" : "bad"}`} /> ComfyUI: {health.comfyui.ok ? t("set.ok") : t("set.down")}
            </p>
          </div>
        )}
      </div>

      {askAdult && (
        <Modal title={t("adult.title")} onClose={() => setAskAdult(false)}>
          <p>{t("adult.body")}</p>
          <div className="row end">
            <button className="btn ghost" onClick={() => setAskAdult(false)}>
              {t("common.cancel")}
            </button>
            <button
              className="btn primary"
              onClick={() => {
                setAskAdult(false);
                patch({ nsfw: true });
                void save({ confirm_adult: true }, { nsfw: true });
              }}
            >
              {t("adult.confirm")}
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
