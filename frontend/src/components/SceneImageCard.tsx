import { useEffect, useState } from "react";
import { api, ApiError, type SceneImage } from "../api";
import { useI18n } from "../i18n";
import { Modal, Spinner } from "./ui";

const POLL_MS = 2000;

/** Polls until the image is done, then offers fullscreen, prompt editing and regeneration. */
export function SceneImageCard({ image, onReplace }: { image: SceneImage; onReplace: (oldId: number, next: SceneImage) => void }) {
  const { t } = useI18n();
  const [img, setImg] = useState(image);
  const [fullscreen, setFullscreen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [prompt, setPrompt] = useState("");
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

  const regenerate = async (newPrompt?: string) => {
    setError(null);
    try {
      const next = await api.regenerateImage(img.id, newPrompt);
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
            onClick={() => {
              setPrompt(img.prompt);
              setEditing(true);
            }}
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
          <textarea className="input mono" rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          {img.negative && <p className="muted small mono negative">− {img.negative}</p>}
          {error && <p className="error">{error}</p>}
          <div className="row end">
            <button className="btn ghost" onClick={() => setEditing(false)}>
              {t("common.cancel")}
            </button>
            <button className="btn primary" disabled={!prompt.trim()} onClick={() => regenerate(prompt.trim())}>
              {t("img.apply")}
            </button>
          </div>
        </Modal>
      )}
    </figure>
  );
}
