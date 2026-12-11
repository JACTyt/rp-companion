import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type TextareaHTMLAttributes } from "react";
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

/** A stable hue per name, so characters without a picture still look different from each other. */
function nameHue(name: string): number {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.codePointAt(0)!) % 360;
  return h;
}

export function Portrait({ url, name, pending, size = "md" }: { url: string | null; name: string; pending?: boolean; size?: "sm" | "md" | "lg" }) {
  const [loaded, setLoaded] = useState(false);
  useEffect(() => setLoaded(false), [url]);
  return (
    <div className={`portrait portrait-${size}`} style={{ ["--hue" as string]: nameHue(name) }}>
      {url ? (
        <img src={url} alt={name} loading="lazy" className={loaded ? "loaded" : ""} onLoad={() => setLoaded(true)} />
      ) : (
        <span className="portrait-initial">{name.slice(0, 1).toUpperCase()}</span>
      )}
      {pending && <span className="portrait-pending" aria-hidden />}
    </div>
  );
}

/**
 * A text field with a dropdown of suggestions: pick one or type any value.
 * Typing filters the list; the chevron shows every option. Keys: ↑ ↓ Enter Esc.
 */
export function Combobox(props: {
  value: string;
  options: string[];
  onChange: (v: string) => void;
  labelId?: string;
  placeholder?: string;
  mono?: boolean;
}) {
  const { t } = useI18n();
  const { value, options, onChange } = props;
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<string | null>(null); // null: show everything
  const [active, setActive] = useState(-1);
  const root = useRef<HTMLDivElement>(null);
  const listId = useId();
  const shown = filter === null ? options : options.filter((o) => o.toLowerCase().includes(filter.toLowerCase()));

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => !root.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  const show = (all: boolean) => {
    if (all) setFilter(null);
    setActive(Math.max(0, (all ? options : shown).indexOf(value)));
    setOpen(true);
  };
  const pick = (o: string) => {
    onChange(o);
    setOpen(false);
    setFilter(null);
  };

  return (
    <div className={`combo ${open ? "open" : ""}`} ref={root}>
      <input
        className={`input ${props.mono ? "mono" : ""}`}
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-labelledby={props.labelId}
        aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
        value={value}
        placeholder={props.placeholder}
        spellCheck={false}
        onChange={(e) => {
          onChange(e.target.value);
          setFilter(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            if (!open) return show(true);
            const n = shown.length;
            if (n) setActive((i) => (i + (e.key === "ArrowDown" ? 1 : n - 1)) % n);
          } else if (e.key === "Enter" && open && shown[active]) {
            e.preventDefault();
            pick(shown[active]);
          } else if (e.key === "Escape" && open) {
            e.stopPropagation();
            setOpen(false);
          }
        }}
      />
      <button type="button" className="combo-toggle" tabIndex={-1} aria-label={t("combo.show")} onClick={() => (open ? setOpen(false) : show(true))}>
        <svg viewBox="0 0 24 24" aria-hidden><path d="M6 9l6 6 6-6" /></svg>
      </button>
      {open && (
        <ul className="combo-menu" role="listbox" id={listId}>
          {shown.map((o, i) => (
            <li
              key={o}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={o === value}
              className={`${i === active ? "active" : ""} ${o === value ? "selected" : ""}`}
              onPointerDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => pick(o)}
            >
              <span>{o}</span>
              {o === value && <svg viewBox="0 0 24 24" aria-hidden><path d="M5 12l5 5 9-10" /></svg>}
            </li>
          ))}
          {!shown.length && <li className="combo-empty">{options.length ? t("combo.noMatch") : t("combo.noOptions")}</li>}
        </ul>
      )}
    </div>
  );
}

/** A row of radio buttons shown as one segmented control. */
export function Segmented<T extends string>(props: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; labelId?: string }) {
  const name = useId();
  return (
    <div className="segmented" role="radiogroup" aria-labelledby={props.labelId}>
      {props.options.map((o) => (
        <label key={o.value} className={`seg ${o.value === props.value ? "on" : ""}`}>
          <input type="radio" name={name} value={o.value} checked={o.value === props.value} onChange={() => props.onChange(o.value)} />
          <span>{o.label}</span>
        </label>
      ))}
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

/** A textarea that grows with its text, so long setups and prompts are readable without scrolling inside the field. */
export function AutoTextarea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const fit = () => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`; // + borders
  };
  useLayoutEffect(fit, [props.value]);
  // Narrower panels wrap more lines: refit when the width changes.
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let width = el.clientWidth;
    const ro = new ResizeObserver(() => {
      if (el.clientWidth !== width) {
        width = el.clientWidth;
        fit();
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return <textarea {...props} ref={ref} className={`${props.className ?? ""} autosize`} />;
}

/** A section that folds to a one-line preview and opens to its full content. */
export function Expandable(props: { title: ReactNode; count?: number; preview?: string; defaultOpen?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(!!props.defaultOpen);
  const id = useId();
  return (
    <section className={`expand ${open ? "open" : ""}`}>
      <button type="button" className="expand-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <span className="expand-title">{props.title}</span>
        {props.count !== undefined && <span className="expand-count">{props.count}</span>}
        <span className="expand-preview">{!open && props.preview}</span>
        <svg viewBox="0 0 24 24" aria-hidden><path d="M6 9l6 6 6-6" /></svg>
      </button>
      {/* Mounted only while open, so auto-growing fields measure their full text when shown. */}
      {open && (
        <div className="expand-body" id={id}>
          {props.children}
        </div>
      )}
    </section>
  );
}

export const tagCount = (text: string) => text.split(",").filter((t) => t.trim()).length;
