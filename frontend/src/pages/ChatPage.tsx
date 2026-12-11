import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, SHOTS, streamTurn, type GameState, type Shot, type Message, type Mood, type SceneImage, type TurnEvent } from "../api";
import { MemoryPanel } from "../components/MemoryPanel";
import { SceneImageCard } from "../components/SceneImageCard";
import { AutoTextarea, ConfirmDialog, Portrait, RichText, Spinner } from "../components/ui";
import { useI18n } from "../i18n";
import { music } from "../music";

const MUSIC_KEY = "rpc.music";
const VOLUME_KEY = "rpc.musicVolume";

function readPref(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writePref(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage unavailable: preference lasts for this page only */
  }
}

export function ChatPage({ onOpenNav }: { onOpenNav: () => void }) {
  const { sessionId } = useParams();
  const id = Number(sessionId);
  const { t } = useI18n();
  const [game, setGame] = useState<GameState | null>(null);
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const [improving, setImproving] = useState(false);
  const [beforeImprove, setBeforeImprove] = useState<string | null>(null);
  const [shot, setShot] = useState<Shot | "">("");
  const abortRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // Follow new text only while the reader is at the bottom; scrolling up to read stops the follow.
  const stickRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const turnRef = useRef(0);

  const reload = useCallback(() => api.session(id).then(setGame), [id]);

  useEffect(() => {
    setGame(null);
    setMemoryOpen(false);
    stickRef.current = true;
    setAtBottom(true);
    reload().catch((e) => setError(e.message));
    return () => abortRef.current?.abort();
  }, [reload]);

  const followIfStuck = useCallback(() => {
    const el = listRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, []);

  const toBottom = () => {
    const el = listRef.current;
    if (!el) return;
    stickRef.current = true;
    setAtBottom(true);
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  };

  const onScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    stickRef.current = near;
    setAtBottom(near);
  };

  useLayoutEffect(followIfStuck, [game?.messages.length, game?.images, streaming, followIfStuck]);

  // Pictures grow the list when they finish loading; keep the bottom in view if the reader is there.
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    el.addEventListener("load", followIfStuck, true);
    return () => el.removeEventListener("load", followIfStuck, true);
  }, [game !== null, followIfStuck]); // eslint-disable-line react-hooks/exhaustive-deps

  const onEvent = (e: TurnEvent) => {
    switch (e.event) {
      case "user":
        setGame((g) => g && { ...g, messages: [...g.messages, e.data] });
        break;
      case "token":
        setStreaming((s) => (s ?? "") + e.data.text);
        break;
      case "done":
        // The reply is complete: the player can read and send again while mood and pictures are still decided.
        setStreaming(null);
        setBusy(false);
        setGame((g) => g && { ...g, messages: [...g.messages, e.data] });
        break;
      case "mood":
        setGame((g) => g && { ...g, mood: e.data.mood });
        break;
      case "image":
        setGame((g) => g && { ...g, images: [...g.images, e.data] });
        break;
      case "error":
        setError(e.data.detail);
        break;
    }
  };

  const runTurn = async (path: string, body?: unknown) => {
    const turn = ++turnRef.current;
    setBusy(true);
    setError(null);
    setStreaming("");
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await streamTurn(path, body, onEvent, ctrl.signal);
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) setError(String(e));
    } finally {
      if (turn === turnRef.current) {
        // Only the newest turn tidies up; an older stream that was still deciding on pictures must not undo a newer one.
        setStreaming(null);
        setBusy(false);
        abortRef.current = null;
        await reload().catch(() => {});
      }
    }
  };

  const send = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    setBeforeImprove(null);
    stickRef.current = true;
    setAtBottom(true);
    void runTurn(`/sessions/${id}/messages`, { content: text });
  };

  const improve = async () => {
    const text = draft.trim();
    if (!text || improving) return;
    setImproving(true);
    setError(null);
    try {
      const { text: better } = await api.improve(id, text);
      setBeforeImprove(draft);
      setDraft(better);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setImproving(false);
      inputRef.current?.focus();
    }
  };

  const regenerate = () => {
    setGame((g) => {
      if (!g) return g;
      const last = g.messages[g.messages.length - 1];
      return { ...g, messages: g.messages.slice(0, -1), images: g.images.filter((i) => i.after_message_id !== last?.id) };
    });
    void runTurn(`/sessions/${id}/regenerate`);
  };

  const showScene = async () => {
    try {
      const img = await api.requestScene(id, shot || undefined);
      setGame((g) => g && { ...g, images: [...g.images, img] });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const replaceImage = (oldId: number, next: SceneImage) =>
    setGame((g) => g && { ...g, images: g.images.map((i) => (i.id === oldId ? next : i)) });

  if (!game) return <div className="page">{error ? <p className="error">{error}</p> : <Spinner />}</div>;

  const last = game.messages[game.messages.length - 1];
  const imagesAfter = (msgId: number | null) => game.images.filter((i) => i.after_message_id === msgId);
  const portrait = game.character.portrait_url;
  const painting = game.images.some((i) => i.kind === "scene" && (i.status === "queued" || i.status === "running"));
  // The stage shows the newest finished scene; before the first one, the character's portrait.
  const lastScene = [...game.images].reverse().find((i) => i.kind === "scene" && i.status === "done" && i.url && !i.blurred);
  const backdrop = lastScene?.url ?? portrait;

  return (
    <div className={`chat ${memoryOpen ? "with-panel" : ""}`} data-mood={game.mood}>
      <section className="chat-main">
        <div className="stage" aria-hidden>
          {backdrop && <img key={backdrop} src={backdrop} alt="" />}
        </div>
        <header className="chat-head">
          <button className="icon-btn mobile-only" onClick={onOpenNav} aria-label={t("nav.menu")}>
            <svg viewBox="0 0 24 24" aria-hidden><path d="M3 6h18M3 12h18M3 18h18" /></svg>
          </button>
          <Link to={`/scenario/${encodeURIComponent(game.scenario_id)}`} className="chat-who">
            <Portrait url={portrait} name={game.character.name} size="md" />
            <span className="chat-who-text">
              <strong>{game.character.name}</strong>
              <span className="mood-tag"><i className="mood-dot" aria-hidden />{t(`mood.${game.mood}`)}</span>
            </span>
          </Link>
          <div className="chat-tools">
            <MusicControl mood={game.mood} />
            <button className={`tool ${memoryOpen ? "on" : ""}`} onClick={() => setMemoryOpen((o) => !o)} aria-pressed={memoryOpen} title={t("chat.memory")}>
              <svg viewBox="0 0 24 24" aria-hidden><path d="M6 4h12v16l-6-4-6 4z" /></svg>
              <span>{t("chat.memory")}</span>
            </button>
          </div>
        </header>

        <div className="messages" aria-live="polite" ref={listRef} onScroll={onScroll}>
          {imagesAfter(null).map((img) => (
            <SceneImageCard key={img.id} image={img} onReplace={replaceImage} />
          ))}
          {game.messages.map((m) => (
            <div key={m.id} className="message-group">
              <MessageBubble
                m={m}
                name={m.role === "assistant" ? game.character.name : game.player_name}
                portrait={portrait}
                isLast={m.id === last?.id}
                busy={busy}
                editing={editing?.id === m.id ? editing.text : null}
                onEdit={(text) => setEditing({ id: m.id, text })}
                onCancelEdit={() => setEditing(null)}
                onSaveEdit={async (text) => {
                  const saved = await api.editMessage(m.id, text);
                  setGame((g) => g && { ...g, messages: g.messages.map((x) => (x.id === m.id ? saved : x)) });
                  setEditing(null);
                }}
                onRegenerate={regenerate}
                onDelete={() => setConfirmDelete(m.id)}
              />
              {imagesAfter(m.id).map((img) => (
                <SceneImageCard key={img.id} image={img} onReplace={replaceImage} />
              ))}
            </div>
          ))}
          {streaming !== null && (
            <div className="msg assistant">
              <Portrait url={portrait} name={game.character.name} size="sm" />
              <div className="bubble streaming">
                <span className="speaker">{game.character.name}</span>
                {streaming ? <RichText text={streaming} /> : <span className="typing"><i /><i /><i /></span>}
              </div>
            </div>
          )}
          {!busy && last?.role === "user" && (
            <button className="btn ghost sm continue-btn" onClick={() => runTurn(`/sessions/${id}/continue`)}>
              {t("chat.continue")}
            </button>
          )}
          {error && (
            <div className="error-box" role="alert">
              {error}
              <button className="icon-btn" onClick={() => setError(null)} aria-label={t("common.close")}>
                ✕
              </button>
            </div>
          )}
        </div>

        {!atBottom && (
          <button type="button" className="jump" onClick={toBottom}>
            <svg viewBox="0 0 24 24" aria-hidden><path d="M12 5v14M6 13l6 6 6-6" /></svg>
            {streaming !== null ? t("chat.newText") : t("chat.latest")}
          </button>
        )}
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send();
          }}
        >
          <textarea
            ref={inputRef}
            className="composer-input"
            rows={1}
            value={draft}
            placeholder={t("chat.placeholder")}
            readOnly={improving}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send();
              }
            }}
            maxLength={4000}
          />
          <div className="composer-tools">
          <button
            type="button"
            className="picture"
            onClick={showScene}
            disabled={painting}
            title={t("chat.showScene")}
            aria-label={t("chat.showScene")}
          >
            {painting ? (
              <Spinner />
            ) : (
              <svg viewBox="0 0 24 24" aria-hidden><path d="M4 7h3l2-2h6l2 2h3v12H4zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z" /></svg>
            )}
            <span>{t("chat.showScene")}</span>
          </button>
          <label className="shot-pick" title={t("shot.label")}>
            <span className="sr-only">{t("shot.label")}</span>
            <select value={shot} onChange={(e) => setShot(e.target.value as Shot | "")}>
              <option value="">{t("shot.auto")}</option>
              {SHOTS.map((s) => (
                <option key={s} value={s}>
                  {t(`shot.${s}`)}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="improve"
            onClick={improve}
            disabled={!draft.trim() || improving || busy}
            title={t("chat.improve")}
            aria-label={t("chat.improve")}
          >
            {improving ? (
              <Spinner />
            ) : (
              <svg viewBox="0 0 24 24" aria-hidden><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" /></svg>
            )}
            <span>{improving ? t("chat.improving") : t("chat.improve")}</span>
          </button>
          <span className="grow" />
          {beforeImprove !== null && (
            <button
              type="button"
              className="chip"
              onClick={() => {
                setDraft(beforeImprove);
                setBeforeImprove(null);
              }}
            >
              {t("chat.undoImprove")}
            </button>
          )}
          {busy ? (
            <button type="button" className="send stop" onClick={() => abortRef.current?.abort()} aria-label={t("chat.stop")}>
              <svg viewBox="0 0 24 24" aria-hidden><rect x="7" y="7" width="10" height="10" rx="1" /></svg>
            </button>
          ) : (
            <button type="submit" className="send" disabled={!draft.trim()} aria-label={t("chat.send")}>
              <svg viewBox="0 0 24 24" aria-hidden><path d="M4 12l16-8-6 16-3-6z" /></svg>
            </button>
          )}
          </div>
        </form>
      </section>

      {memoryOpen && (
        <MemoryPanel
          sessionId={id}
          memory={game.memory}
          setup={game.setup}
          onSaved={(memory) => setGame((g) => g && { ...g, memory })}
          onSetupSaved={(setup) => setGame((g) => g && { ...g, setup })}
          onClose={() => setMemoryOpen(false)}
        />
      )}

      {confirmDelete !== null && (
        <ConfirmDialog
          danger
          text={t("chat.deleteFromConfirm")}
          onCancel={() => setConfirmDelete(null)}
          onConfirm={async () => {
            const mid = confirmDelete;
            setConfirmDelete(null);
            await api.deleteFrom(mid).catch((e) => setError(e.message));
            await reload();
          }}
        />
      )}
    </div>
  );
}

/** Music toggle and volume. The mood comes from the story; music follows it while it is on. */
function MusicControl({ mood }: { mood: Mood }) {
  const { t } = useI18n();
  const [on, setOn] = useState(() => readPref(MUSIC_KEY, "0") === "1");
  const [volume, setVolume] = useState(() => Number(readPref(VOLUME_KEY, "0.6")) || 0.6);
  const [open, setOpen] = useState(false);
  const moodRef = useRef(mood);
  moodRef.current = mood;

  useEffect(() => {
    api.music().then((lib) => music.setLibrary(lib)).catch(() => {});
    music.setVolume(volume);
    return () => music.stop(); // no music outside the chat
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Music was on last time: browsers need a gesture before audio, so start on the first click or key press.
  useEffect(() => {
    if (!on || music.playing) return;
    const resume = () => music.start(moodRef.current);
    document.addEventListener("pointerdown", resume, { once: true });
    document.addEventListener("keydown", resume, { once: true });
    return () => {
      document.removeEventListener("pointerdown", resume);
      document.removeEventListener("keydown", resume);
    };
  }, [on]);

  useEffect(() => {
    if (on && music.playing) music.setMood(mood);
  }, [mood, on]);

  const toggle = () => {
    const next = !on;
    setOn(next);
    writePref(MUSIC_KEY, next ? "1" : "0");
    if (next) music.start(mood);
    else music.stop();
  };

  return (
    <div className="music">
      <button className={`tool ${on ? "on" : ""}`} onClick={toggle} aria-pressed={on} title={on ? t("music.off") : t("music.on")}>
        <svg viewBox="0 0 24 24" aria-hidden>
          <path d="M9 18V5l11-2v13" />
          <circle cx="6" cy="18" r="3" />
          <circle cx="17" cy="16" r="3" />
          {!on && <path d="M3 3l18 18" />}
        </svg>
        <span>{on ? t("music.off") : t("music.on")}</span>
      </button>
      {on && (
        <button className="tool volume-btn" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={t("music.volume")}>
          <svg viewBox="0 0 24 24" aria-hidden><path d="M4 9v6h4l5 4V5L8 9zM16 9a4 4 0 0 1 0 6" /></svg>
        </button>
      )}
      {on && open && (
        <label className="volume-pop">
          <span className="sr-only">{t("music.volume")}</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={volume}
            onChange={(e) => {
              const v = Number(e.target.value);
              setVolume(v);
              music.setVolume(v);
              writePref(VOLUME_KEY, String(v));
            }}
          />
        </label>
      )}
    </div>
  );
}

function MessageBubble(props: {
  m: Message;
  name: string;
  portrait: string | null;
  isLast: boolean;
  busy: boolean;
  editing: string | null;
  onEdit: (text: string) => void;
  onCancelEdit: () => void;
  onSaveEdit: (text: string) => Promise<void>;
  onRegenerate: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  const { m, editing } = props;
  return (
    <div className={`msg ${m.role}`}>
      {m.role === "assistant" && <Portrait url={props.portrait} name={props.name} size="sm" />}
      <div className="bubble">
        {m.role === "assistant" && <span className="speaker">{props.name}</span>}
        {editing !== null ? (
          <div className="stack">
            <AutoTextarea className="input" rows={3} value={editing} onChange={(e) => props.onEdit(e.target.value)} autoFocus />
            <div className="row end">
              <button className="btn ghost sm" onClick={props.onCancelEdit}>
                {t("chat.cancel")}
              </button>
              <button className="btn primary sm" disabled={!editing.trim()} onClick={() => props.onSaveEdit(editing.trim())}>
                {t("chat.save")}
              </button>
            </div>
          </div>
        ) : (
          <RichText text={m.content} />
        )}
        {editing === null && !props.busy && (
          <div className="bubble-actions">
            {props.isLast && m.role === "assistant" && (
              <button className="chip" onClick={props.onRegenerate}>
                {t("chat.regenerate")}
              </button>
            )}
            <button className="chip" onClick={() => props.onEdit(m.content)}>
              {t("chat.edit")}
            </button>
            <button className="chip danger" onClick={props.onDelete}>
              {t("chat.deleteFrom")}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
