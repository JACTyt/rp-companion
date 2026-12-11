import { useEffect, useState } from "react";
import { api, ApiError, type SceneImage } from "../api";
import { useI18n } from "../i18n";
import { AutoTextarea, Expandable, Modal, Spinner, tagCount } from "./ui";

const POLL_MS = 2000;

/** Polls until the image is done, then offers fullscreen, prompt editing and regeneration. */
export function SceneImageCard({ image, onReplace }: { image: SceneImage; onReplace: (oldId: number, next: SceneImage) => void }) {
  const { t } = useI18n();
  const [img, setImg] = useState(image);
  const [fullscreen, setFullscreen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [checkpoint, setCheckpoint] = useState("");
  const [negative, setNegative] = useState("");
  const [checkpoints, setCheckpoints] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setImg(image), [image]);

  useEffect(() => {
    if (img.status === "done" || img.status === "failed") return;
    const timer = setInterval(async () => {
      try {
        const next = await api.image(img.id);
        setImg(next);
        if (next.status === "done" || next.status === "failed") onReplace(next.id, next); // let the chat know it finished
      } catch {
        /* transient */
      }
    }, POLL_MS);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [img.id, img.status]);

  const openEditor = () => {
    setPrompt(img.prompt);
    setCheckpoint(img.checkpoint ?? "");
    setNegative(img.negative_editable ?? "");
    setEditing(true);
    api.checkpoints().then(setCheckpoints).catch(() => setCheckpoints([]));
  };

  const regenerate = async (newPrompt?: string, newCheckpoint?: string, newNegative?: string) => {
    setError(null);
    try {
      const next = await api.regenerateImage(img.id, newPrompt, newCheckpoint, newNegative);
      setEditing(false);
      onReplace(img.id, next);
    } catch (e) {
      setError(e instanceof ApiError ? `${e.message}${e.data.matches ? `: ${(e.data.matches as string[]).join(", ")}` : ""}` : String(e));
    }
  };

  return (
    <figure className={`scene-card status-${img.status}`}>
      {img.status === "done" && img.url ? (
        <button className="scene-img-btn" onClick={() => setFullscreen(true)} aria-label="fullscreen">
          <img src={img.url} alt="" className={img.blurred ? "blurred" : ""} />
          {img.blurred && <span className="scene-blur-note">{t("img.blurred")}</span>}
        </button>
      ) : (
        <div className="scene-placeholder">
          {img.status === "failed" ? (
            <span title={img.error ?? ""}>{t("img.failed")}</span>
          ) : (
            <>
              <Spinner />
              <span>{img.status === "running" ? t("img.running") : t("img.queued")}</span>
            </>
          )}
        </div>
      )}
      {(img.status === "done" || img.status === "failed") && (
        <figcaption className="scene-actions">
          <button className="chip" onClick={() => regenerate()}>
            ↻ {t("img.regenerate")}
          </button>
          <button
            className="chip"
            onClick={openEditor}
          >
            ✎ {t("img.prompt")}
          </button>
        </figcaption>
      )}
      {fullscreen && img.url && (
        <div className="lightbox" onClick={() => setFullscreen(false)} role="dialog" aria-modal="true">
          <img src={img.url} alt="" />
        </div>
      )}
      {editing && (
        <Modal title={t("img.prompt")} onClose={() => setEditing(false)} wide>
          <p className="muted small">{t("img.promptHint")}</p>
          <Expandable title={t("img.prompt")} count={tagCount(prompt)} preview={prompt} defaultOpen>
            <AutoTextarea className="input mono" rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} autoFocus />
          </Expandable>
          <label className="field">
            <span>{t("img.model")}</span>
            <select className="input" value={checkpoint} onChange={(e) => setCheckpoint(e.target.value)}>
              <option value="">{t("img.modelDefault")}</option>
              {[...new Set([...(checkpoint ? [checkpoint] : []), ...checkpoints])].map((c) => (
                <option key={c} value={c}>
                  {c.replace(/\.safetensors$/, "")}
                </option>
              ))}
            </select>
            {checkpoints.length <= 1 && <small>{t("img.modelHint")}</small>}
          </label>
          <Expandable title={t("img.negative")} count={tagCount(negative)} preview={negative}>
            <AutoTextarea className="input mono" rows={3} value={negative} onChange={(e) => setNegative(e.target.value)} autoFocus />
          </Expandable>
          {img.negative_locked && (
            <Expandable title={<>🔒 {t("img.negativeLocked")}</>} count={tagCount(img.negative_locked)} preview={img.negative_locked}>
              <p className="mono small locked-negative">{img.negative_locked}</p>
            </Expandable>
          )}
          {error && <p className="error">{error}</p>}
          <div className="row end">
            <button className="btn ghost" onClick={() => setEditing(false)}>
              {t("common.cancel")}
            </button>
            <button className="btn primary" disabled={!prompt.trim()} onClick={() => regenerate(prompt.trim(), checkpoint, negative)}>
              {t("img.apply")}
            </button>
          </div>
        </Modal>
      )}
    </figure>
  );
}
