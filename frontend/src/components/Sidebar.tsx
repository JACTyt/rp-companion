import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { api, type Lang, type RecentSession } from "../api";
import { LANGUAGE_NAMES, useI18n } from "../i18n";
import { Portrait } from "./ui";

/** Strip *action* markers so the preview reads as plain text. */
const preview = (text: string) => text.replace(/\*/g, "").replace(/\s+/g, " ").trim();

export function Sidebar({ open, onNavigate }: { open: boolean; onNavigate: () => void }) {
  const { t, lang, setLang } = useI18n();
  const location = useLocation();
  const [chats, setChats] = useState<RecentSession[] | null>(null);

  // Refresh on every navigation (new games and messages change the order) and when the tab regains focus.
  useEffect(() => {
    const load = () => api.recentSessions().then(setChats).catch(() => setChats([]));
    load();
    window.addEventListener("focus", load);
    return () => window.removeEventListener("focus", load);
  }, [location.pathname]);

  return (
    <aside className={`sidebar ${open ? "open" : ""}`} aria-label={t("nav.menu")}>
      <NavLink to="/" className="brand" onClick={onNavigate}>
        <img src="/favicon.svg" alt="" width={26} height={26} />
        <span>RP Companion</span>
      </NavLink>

      <nav className="side-nav">
        <NavLink to="/" end onClick={onNavigate}>
          <svg viewBox="0 0 24 24" aria-hidden><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z" /></svg>
          {t("nav.library")}
        </NavLink>
        <NavLink to="/settings" onClick={onNavigate}>
          <svg viewBox="0 0 24 24" aria-hidden><path d="M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zm8.5 4-.1-1.2 2-1.6-2-3.4-2.4 1a8 8 0 0 0-2-1.2L15.6 3h-4l-.4 2.6a8 8 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a8 8 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a8 8 0 0 0 2 1.2l.4 2.6h4l.4-2.6a8 8 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6.1-1.2z" /></svg>
          {t("nav.settings")}
        </NavLink>
      </nav>

      <h2 className="side-heading">{t("nav.chats")}</h2>
      <ul className="chat-list">
        {chats?.length === 0 && <li className="chat-empty">{t("nav.noChats")}</li>}
        {chats?.map((c) => (
          <li key={c.id}>
            <NavLink to={`/play/${c.id}`} className="chat-item" onClick={onNavigate} data-mood={c.mood}>
              <Portrait url={c.portrait_url} name={c.character_name} size="sm" />
              <span className="chat-item-text">
                <span className="chat-item-top">
                  <strong>{c.character_name}</strong>
                  <time dateTime={c.updated_at}>{shortTime(c.updated_at, lang)}</time>
                </span>
                <span className="chat-item-snippet">
                  {c.last_role === "user" && <span className="you">{c.player_name}: </span>}
                  {preview(c.last_message)}
                </span>
              </span>
            </NavLink>
          </li>
        ))}
      </ul>

      <label className="side-lang">
        <span className="sr-only">Language</span>
        <select className="input" value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
          {(Object.keys(LANGUAGE_NAMES) as Lang[]).map((l) => (
            <option key={l} value={l}>
              {LANGUAGE_NAMES[l]}
            </option>
          ))}
        </select>
      </label>
    </aside>
  );
}

function shortTime(iso: string, lang: Lang): string {
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString(lang, { day: "numeric", month: "short" });
}
