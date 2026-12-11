import { useEffect, useState } from "react";
import { api, type ChatSetup, type Memory } from "../api";
import { useI18n } from "../i18n";
import { AutoTextarea, Spinner } from "./ui";

type PanelTab = "setup" | "memory";

/** Side panel of a chat: its own story setup, and what the character remembers so far. */
export function MemoryPanel(props: {
  sessionId: number;
  memory: Memory;
  setup: ChatSetup;
  onSaved: (m: Memory) => void;
  onSetupSaved: (s: ChatSetup) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [tab, setTab] = useState<PanelTab>("setup");
  return (
    <aside className="memory-panel" aria-label={t("mem.title")}>
      <header className="panel-head">
        <div className="panel-tabs" role="tablist">
          {(["setup", "memory"] as const).map((k) => (
            <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
              {k === "setup" ? t("mem.tabSetup") : t("mem.tabMemory")}
            </button>
          ))}
        </div>
        <button className="icon-btn" onClick={props.onClose} aria-label={t("common.close")}>
          ✕
        </button>
      </header>
      {tab === "setup" ? (
        <SetupForm sessionId={props.sessionId} setup={props.setup} onSaved={props.onSetupSaved} />
      ) : (
        <MemoryForm sessionId={props.sessionId} memory={props.memory} onSaved={props.onSaved} />
      )}
    </aside>
  );
}

const SETUP_FIELDS = ["scenario", "description", "personality"] as const;

function SetupForm({ sessionId, setup, onSaved }: { sessionId: number; setup: ChatSetup; onSaved: (s: ChatSetup) => void }) {
  const { t } = useI18n();
  const [draft, setDraft] = useState(setup);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setDraft(setup), [setup]);

  const labels = { scenario: t("sc.background"), description: t("sc.character"), personality: t("setup.personality") };
  const dirty = SETUP_FIELDS.some((f) => draft[f] !== setup[f]);

  const save = async (next: Omit<ChatSetup, "custom">) => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.saveSetup(sessionId, next));
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <p className="muted small">{t("setup.hint")}</p>
      {SETUP_FIELDS.map((f) => (
        <label key={f} className="field">
          <span className="field-head">
            {labels[f]}
            {setup.custom.includes(f) && (
              <button
                type="button"
                className="chip"
                title={t("setup.reset")}
                onClick={() => save({ ...draft, [f]: "" })}
                disabled={busy}
              >
                {t("setup.custom")} · ↺
              </button>
            )}
          </span>
          <AutoTextarea
            className="input"
            rows={f === "personality" ? 2 : 3}
            value={draft[f]}
            onChange={(e) => setDraft({ ...draft, [f]: e.target.value })}
          />
        </label>
      ))}
      {error && <p className="error">{error}</p>}
      <div className="row">
        <button className="btn primary" onClick={() => save(draft)} disabled={busy || !dirty}>
          {busy ? <Spinner /> : saved ? `✓ ${t("mem.saved")}` : t("setup.save")}
        </button>
      </div>
    </>
  );
}

function MemoryForm({ sessionId, memory, onSaved }: { sessionId: number; memory: Memory; onSaved: (m: Memory) => void }) {
  const { t } = useI18n();
  const [summary, setSummary] = useState(memory.summary);
  const [facts, setFacts] = useState<string[]>(memory.facts);
  const [newFact, setNewFact] = useState("");
  const [busy, setBusy] = useState<"save" | "summarize" | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSummary(memory.summary);
    setFacts(memory.facts);
  }, [memory]);

  const run = async (kind: "save" | "summarize") => {
    setBusy(kind);
    setError(null);
    try {
      const allFacts = newFact.trim() ? [...facts, newFact.trim()] : facts;
      const m = kind === "save" ? await api.saveMemory(sessionId, { summary, facts: allFacts }) : await api.summarize(sessionId);
      setNewFact("");
      onSaved(m);
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <p className="muted small">{t("mem.hint")}</p>
      <label className="field">
        <span>{t("mem.summary")}</span>
        <AutoTextarea className="input" rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} />
      </label>
      <div className="field">
        <span>{t("mem.facts")}</span>
        <ul className="facts">
          {facts.map((f, i) => (
            <li key={i}>
              <input className="input" value={f} onChange={(e) => setFacts(facts.map((x, j) => (j === i ? e.target.value : x)))} />
              <button className="icon-btn" aria-label={t("common.delete")} onClick={() => setFacts(facts.filter((_, j) => j !== i))}>
                ✕
              </button>
            </li>
          ))}
          <li>
            <input
              className="input"
              placeholder={t("mem.newFact")}
              value={newFact}
              onChange={(e) => setNewFact(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && newFact.trim()) {
                  setFacts([...facts, newFact.trim()]);
                  setNewFact("");
                }
              }}
            />
          </li>
        </ul>
      </div>
      {error && <p className="error">{error}</p>}
      <div className="row">
        <button className="btn primary" onClick={() => run("save")} disabled={busy !== null}>
          {busy === "save" ? <Spinner /> : saved ? `✓ ${t("mem.saved")}` : t("mem.save")}
        </button>
        <button className="btn ghost" onClick={() => run("summarize")} disabled={busy !== null}>
          {busy === "summarize" ? <Spinner /> : t("mem.summarize")}
        </button>
      </div>
    </>
  );
}
