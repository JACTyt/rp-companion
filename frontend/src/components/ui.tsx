import { useEffect, useRef, type ReactNode } from "react";
import { useI18n } from "../i18n";

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const { t } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  // Callers pass a new onClose on every render; keep the latest in a ref so the effect below runs only once.
  // Re-running it focused the dialog on every keystroke and pulled the caret out of its text fields.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && closeRef.current();
    document.addEventListener("keydown", onKey);
    if (!ref.current?.contains(document.activeElement)) ref.current?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "modal-wide" : ""}`} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref}>
        <header className="modal-head">
          <h2>{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label={t("common.close")}>
            ✕
          </button>
        </header>
        {children}
      </div>
    </div>
  );
}

export function ConfirmDialog({ text, onConfirm, onCancel, danger }: { text: string; onConfirm: () => void; onCancel: () => void; danger?: boolean }) {
  const { t } = useI18n();
  return (
    <Modal title={t("common.confirm")} onClose={onCancel}>
      <p>{text}</p>
      <div className="row end">
        <button className="btn ghost" onClick={onCancel}>
          {t("common.cancel")}
        </button>
        <button className={`btn ${danger ? "danger" : "primary"}`} onClick={onConfirm} autoFocus>
          {danger ? t("common.delete") : t("common.confirm")}
        </button>
      </div>
    </Modal>
  );
}

export function Portrait({ url, name, pending, size = "md" }: { url: string | null; name: string; pending?: boolean; size?: "sm" | "md" | "lg" }) {
  return (
    <div className={`portrait portrait-${size}`}>
      {url ? <img src={url} alt={name} loading="lazy" /> : <span className="portrait-initial">{name.slice(0, 1).toUpperCase()}</span>}
      {pending && <span className="portrait-pending" aria-hidden />}
    </div>
  );
}

/** Roleplay text: *actions* render as muted italics, speech as plain text. */
export function RichText({ text }: { text: string }) {
  const paragraphs = text.split(/\n{2,}|\n/).filter((p) => p.trim());
  return (
    <>
      {paragraphs.map((p, i) => (
        <p key={i}>
          {p.split(/(\*[^*]+\*?)/g).map((part, j) =>
            part.startsWith("*") ? (
              <em key={j} className="action">
                {part.replace(/^\*|\*$/g, "")}
              </em>
            ) : (
              <span key={j}>{part}</span>
            ),
          )}
        </p>
      ))}
    </>
  );
}

export function Spinner() {
  return <span className="spinner" aria-hidden />;
}

export function Toggle({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="toggle-track" aria-hidden />
      <span className="toggle-text">
        <span>{label}</span>
        {hint && <small>{hint}</small>}
      </span>
    </label>
  );
}
