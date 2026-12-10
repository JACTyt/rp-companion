import { useState } from "react";
import { api, ApiError, type ScenarioSummary } from "../api";
import { useI18n, type Key } from "../i18n";
import { Modal, Spinner } from "./ui";

export function ImportDialog({ onClose, onImported }: { onClose: () => void; onImported: (s: ScenarioSummary) => void }) {
  const { t } = useI18n();
  const [file, setFile] = useState<File | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [age, setAge] = useState("");
  const [rating, setRating] = useState<"sfw" | "nsfw">("sfw");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (f: File | null = file, need: string[] = missing) => {
    if (!f) return;
    setBusy(true);
    setError(null);
    try {
      const extra: { age?: number; content_rating?: string } = {};
      if (need.includes("age")) extra.age = Number(age);
      if (need.includes("content_rating")) extra.content_rating = rating;
      onImported(await api.importScenario(f, extra));
    } catch (e) {
      if (e instanceof ApiError && e.code === "needs_info") {
        setMissing((e.data.missing as string[]) ?? []);
      } else if (e instanceof ApiError && e.code) {
        const key = `import.err.${e.code}` as Key;
        const translated = t(key, { matches: ((e.data.matches as string[]) ?? []).join(", ") });
        setError(translated === key ? e.message : translated);
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={t("import.title")} onClose={onClose}>
      <p className="muted">{t("import.hint")}</p>
      <label className="file-drop">
        <input
          type="file"
          accept=".json,.png,application/json,image/png"
          onChange={(e) => {
            const f = e.target.files?.[0] ?? null;
            setFile(f);
            setMissing([]);
            setError(null);
            if (f) void submit(f, []);
          }}
        />
        <span>{file ? file.name : t("import.choose")}</span>
      </label>
      {missing.length > 0 && (
        <div className="stack">
          <p>{t("import.needsInfo")}</p>
          {missing.includes("age") && (
            <label className="field">
              <span>{t("import.age")}</span>
              <input className="input" type="number" min={18} max={1000} value={age} onChange={(e) => setAge(e.target.value)} />
            </label>
          )}
          {missing.includes("content_rating") && (
            <label className="field">
              <span>{t("import.rating")}</span>
              <select className="input" value={rating} onChange={(e) => setRating(e.target.value as "sfw" | "nsfw")}>
                <option value="sfw">{t("import.sfw")}</option>
                <option value="nsfw">{t("import.nsfw")}</option>
              </select>
            </label>
          )}
          <div className="row end">
            <button className="btn primary" disabled={busy || (missing.includes("age") && !age)} onClick={() => submit()}>
              {busy ? <Spinner /> : t("import.submit")}
            </button>
          </div>
        </div>
      )}
      {busy && missing.length === 0 && <Spinner />}
      {error && <p className="error">{error}</p>}
    </Modal>
  );
}
