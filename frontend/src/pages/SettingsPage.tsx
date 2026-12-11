import { useEffect, useState } from "react";
import { api, ApiError, type Lang, type Settings } from "../api";
import { useApp } from "../app-context";
import { Combobox, Modal, Segmented, Spinner, Toggle } from "../components/ui";
import { LANGUAGE_NAMES, useI18n } from "../i18n";

export function SettingsPage() {
  const { t, setLang } = useI18n();
  const { settings, setSettings, health } = useApp();
  const [form, setForm] = useState<Settings | null>(settings);
  const [models, setModels] = useState<string[]>([]);
  const [checkpoints, setCheckpoints] = useState<string[]>([]);
  const [askAdult, setAskAdult] = useState(false);
  const [status, setStatus] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setForm(settings), [settings]);
  useEffect(() => {
    api.models().then(setModels).catch(() => setModels([]));
    api.checkpoints().then(setCheckpoints).catch(() => setCheckpoints([]));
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


  return (
    <div className="page narrow">
      <h1>{t("set.title")}</h1>
      <div className="settings">
        <div className="field">
          <span id="set-lang">{t("set.language")}</span>
          <Segmented
            labelId="set-lang"
            value={form.language}
            onChange={(v) => patch({ language: v })}
            options={(Object.keys(LANGUAGE_NAMES) as Lang[]).map((l) => ({ value: l, label: LANGUAGE_NAMES[l] }))}
          />
          <small>{t("set.languageHint")}</small>
        </div>

        <div className="field">
          <span id="set-model">{t("set.model")}</span>
          <Combobox labelId="set-model" value={form.llm_model} options={models} onChange={(v) => patch({ llm_model: v })} />
          <small>{t("set.modelHint")}</small>
        </div>

        <div className="field">
          <span id="set-style">{t("set.style")}</span>
          <Segmented
            labelId="set-style"
            value={form.style}
            onChange={(v) => patch({ style: v })}
            options={[
              { value: "auto", label: t("set.styleAuto") },
              { value: "anime", label: t("set.styleAnime") },
              { value: "realistic", label: t("set.styleRealistic") },
            ]}
          />
        </div>

        <div className="two-col">
          <div className="field">
            <span id="set-ckpt-anime">{t("set.ckptAnime")}</span>
            <Combobox mono labelId="set-ckpt-anime" value={form.checkpoint_anime} options={checkpoints} onChange={(v) => patch({ checkpoint_anime: v })} />
          </div>
          <div className="field">
            <span id="set-ckpt-real">{t("set.ckptRealistic")}</span>
            <Combobox mono labelId="set-ckpt-real" value={form.checkpoint_realistic} options={checkpoints} onChange={(v) => patch({ checkpoint_realistic: v })} />
          </div>
        </div>
        {checkpoints.length <= 1 && <small className="muted small">{t("img.modelHint")}</small>}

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

