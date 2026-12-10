import { useCallback, useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { api, type Health, type Lang, type Settings } from "./api";
import { AppContext } from "./app-context";
import { I18nProvider, LANGUAGE_NAMES, translate } from "./i18n";
import { ChatPage } from "./pages/ChatPage";
import { LibraryPage } from "./pages/LibraryPage";
import { ScenarioPage } from "./pages/ScenarioPage";
import { SettingsPage } from "./pages/SettingsPage";

const LANG_KEY = "rpc.lang";

function initialLang(): Lang {
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === "en" || saved === "uk" || saved === "ru") return saved;
  } catch {
    /* storage unavailable */
  }
  const nav = navigator.language.slice(0, 2);
  return nav === "uk" || nav === "ru" ? nav : "en";
}

export function App() {
  const [settings, setSettingsState] = useState<Settings | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [lang, setLangState] = useState<Lang>(initialLang);

  const applyLang = useCallback((l: Lang) => {
    setLangState(l);
    document.documentElement.lang = l;
    try {
      localStorage.setItem(LANG_KEY, l);
    } catch {
      /* ignore */
    }
  }, []);

  const setSettings = useCallback(
    (s: Settings) => {
      setSettingsState(s);
      applyLang(s.language);
    },
    [applyLang],
  );

  useEffect(() => {
    api.settings().then(setSettings).catch(() => {});
    const poll = () => api.health().then(setHealth).catch(() => setHealth(null));
    poll();
    const timer = setInterval(poll, 15000);
    return () => clearInterval(timer);
  }, [setSettings]);

  const setLang = async (l: Lang) => {
    applyLang(l);
    try {
      setSettings(await api.saveSettings({ language: l }));
    } catch {
      /* offline backend: keep local choice */
    }
  };

  const t = (k: Parameters<typeof translate>[1], v?: Record<string, string | number>) => translate(lang, k, v);

  return (
    <I18nProvider lang={lang} setLang={setLang}>
      <AppContext.Provider value={{ settings, setSettings, health }}>
        <div className="app">
          <header className="topbar">
            <NavLink to="/" className="brand">
              <img src="/favicon.svg" alt="" width={28} height={28} />
              <span>RP Companion</span>
            </NavLink>
            <nav className="topnav">
              <NavLink to="/" end>
                {t("nav.library")}
              </NavLink>
              <NavLink to="/settings">{t("nav.settings")}</NavLink>
              <select className="lang-select" value={lang} onChange={(e) => setLang(e.target.value as Lang)} aria-label="Language">
                {(Object.keys(LANGUAGE_NAMES) as Lang[]).map((l) => (
                  <option key={l} value={l}>
                    {LANGUAGE_NAMES[l]}
                  </option>
                ))}
              </select>
            </nav>
          </header>
          <HealthBanner health={health} t={t} />
          <main className="main">
            <Routes>
              <Route path="/" element={<LibraryPage />} />
              <Route path="/scenario/:id" element={<ScenarioPage />} />
              <Route path="/play/:sessionId" element={<ChatPage />} />
              <Route path="/settings" element={<SettingsPage />} />
            </Routes>
          </main>
        </div>
      </AppContext.Provider>
    </I18nProvider>
  );
}

function HealthBanner({ health, t }: { health: Health | null; t: (k: Parameters<typeof translate>[1], v?: Record<string, string | number>) => string }) {
  if (!health) return null;
  const notes: string[] = [];
  if (!health.llm.ok) notes.push(t("health.llmDown"));
  else if (!health.llm.model_available) notes.push(t("health.modelMissing", { model: health.llm.model }));
  if (!health.comfyui.ok) notes.push(t("health.comfyDown"));
  if (!notes.length) return null;
  return (
    <div className="banner" role="status">
      {notes.map((n) => (
        <span key={n}>{n}</span>
      ))}
    </div>
  );
}
