import { useCallback, useEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, type Health, type Lang, type Settings } from "./api";
import { AppContext } from "./app-context";
import { Sidebar } from "./components/Sidebar";
import { I18nProvider, translate, type T } from "./i18n";
import { ChatPage } from "./pages/ChatPage";
import { GalleryIndexPage, GalleryPage } from "./pages/GalleryPage";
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
  const [navOpen, setNavOpen] = useState(false);
  const location = useLocation();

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

  useEffect(() => setNavOpen(false), [location.pathname]);

  const setLang = async (l: Lang) => {
    applyLang(l);
    try {
      setSettings(await api.saveSettings({ language: l }));
    } catch {
      /* offline backend: keep local choice */
    }
  };

  const t: T = (k, v) => translate(lang, k, v);
  const inChat = location.pathname.startsWith("/play/");

  return (
    <I18nProvider lang={lang} setLang={setLang}>
      <AppContext.Provider value={{ settings, setSettings, health }}>
        <div className={`shell ${inChat ? "in-chat" : ""}`}>
          <Sidebar open={navOpen} onNavigate={() => setNavOpen(false)} />
          {navOpen && <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden />}
          <div className="shell-main">
            <header className="mobile-bar">
              <button className="icon-btn" onClick={() => setNavOpen(true)} aria-label={t("nav.menu")}>
                <svg viewBox="0 0 24 24" aria-hidden><path d="M3 6h18M3 12h18M3 18h18" /></svg>
              </button>
              <NavLink to="/" className="brand">RP Companion</NavLink>
            </header>
            <HealthBanner health={health} t={t} />
            <main className="main">
              <Routes>
                <Route path="/" element={<LibraryPage />} />
                <Route path="/scenario/:id" element={<ScenarioPage />} />
                <Route path="/play/:sessionId" element={<ChatPage onOpenNav={() => setNavOpen(true)} />} />
                <Route path="/gallery" element={<GalleryIndexPage />} />
                <Route path="/gallery/:id" element={<GalleryPage />} />
                <Route path="/settings" element={<SettingsPage />} />
              </Routes>
            </main>
          </div>
        </div>
      </AppContext.Provider>
    </I18nProvider>
  );
}

function HealthBanner({ health, t }: { health: Health | null; t: T }) {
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
