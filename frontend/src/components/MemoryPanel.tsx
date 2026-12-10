import { useEffect, useState } from "react";
import { api, type Memory } from "../api";
import { useI18n } from "../i18n";
import { Spinner } from "./ui";

export function MemoryPanel({ sessionId, memory, onSaved, onClose }: { sessionId: number; memory: Memory; onSaved: (m: Memory) => void; onClose: () => void }) {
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
    <aside className="memory-panel" aria-label={t("mem.title")}>
      <header className="panel-head">
        <h2>{t("mem.title")}</h2>
        <button className="icon-btn" onClick={onClose} aria-label={t("common.close")}>
          ✕
        </button>
      </header>
      <p className="muted small">{t("mem.hint")}</p>
      <label className="field">
        <span>{t("mem.summary")}</span>
        <textarea className="input" rows={8} value={summary} onChange={(e) => setSummary(e.target.value)} />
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
    </aside>
  );
}
