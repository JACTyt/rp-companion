import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, streamTurn, type GameState, type Message, type SceneImage, type TurnEvent } from "../api";
import { MemoryPanel } from "../components/MemoryPanel";
import { SceneImageCard } from "../components/SceneImageCard";
import { ConfirmDialog, Portrait, RichText, Spinner } from "../components/ui";
import { useI18n } from "../i18n";

export function ChatPage() {
  const { sessionId } = useParams();
  const id = Number(sessionId);
  const { t } = useI18n();
  const [game, setGame] = useState<GameState | null>(null);
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const reload = useCallback(() => api.session(id).then(setGame), [id]);

  useEffect(() => {
    reload().catch((e) => setError(e.message));
    return () => abortRef.current?.abort();
  }, [reload]);

  useLayoutEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [game?.messages.length, game?.images.length, streaming]);

  const onEvent = (e: TurnEvent) => {
    switch (e.event) {
      case "user":
        setGame((g) => g && { ...g, messages: [...g.messages, e.data] });
        break;
      case "token":
        setStreaming((s) => (s ?? "") + e.data.text);
        break;
      case "done":
        setStreaming(null);
        setGame((g) => g && { ...g, messages: [...g.messages, e.data] });
        break;
      case "beat":
        if (e.data.advanced) {
          setNotice(e.data.beat_index < e.data.total ? t("chat.newChapter", { i: e.data.beat_index + 1 }) : t("chat.storyComplete"));
          setTimeout(() => setNotice(null), 5000);
        }
        setGame((g) => g && { ...g, beat_index: e.data.beat_index });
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
      setStreaming(null);
      setBusy(false);
      abortRef.current = null;
      await reload().catch(() => {});
      inputRef.current?.focus();
    }
  };

  const send = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    void runTurn(`/sessions/${id}/messages`, { content: text });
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
      const img = await api.requestScene(id);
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
  const chapter =
    game.beats_total > 0
      ? game.beat_index < game.beats_total
        ? t("sc.chapterOf", { i: game.beat_index + 1, n: game.beats_total })
        : t("sc.freePlay")
      : null;

  return (
    <div className={`chat-layout ${memoryOpen ? "with-panel" : ""}`}>
      <aside className="chat-side">
        <Portrait url={game.character.portrait_url} name={game.character.name} size="lg" />
        <div className="chat-side-info">
          <h2>{game.character.name}</h2>
          {chapter && <span className="chapter">{chapter}</span>}
        </div>
        <div className="chat-side-actions">
          <button className="btn ghost sm" onClick={showScene}>
            📷 <span>{t("chat.showScene")}</span>
          </button>
          <button className={`btn ghost sm ${memoryOpen ? "active" : ""}`} onClick={() => setMemoryOpen((o) => !o)}>
            🧠 <span>{t("chat.memory")}</span>
          </button>
          <Link to={`/scenario/${encodeURIComponent(game.scenario_id)}`} className="btn ghost sm desktop-only">
            ← <span>{t("chat.library")}</span>
          </Link>
        </div>
      </aside>

      <section className="chat-main">
        <div className="messages" aria-live="polite">
          {imagesAfter(null).map((img) => (
            <SceneImageCard key={img.id} image={img} onReplace={replaceImage} />
          ))}
          {game.messages.map((m) => (
            <div key={m.id} className="message-group">
              <MessageBubble
                m={m}
                name={m.role === "assistant" ? game.character.name : game.player_name}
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
            <div className="bubble assistant streaming">
              <div className="bubble-name">{game.character.name}</div>
              {streaming ? <RichText text={streaming} /> : <span className="typing"><i /><i /><i /></span>}
            </div>
          )}
          {!busy && last?.role === "user" && (
            <button className="btn ghost sm continue-btn" onClick={() => runTurn(`/sessions/${id}/continue`)}>
              ▶ {t("chat.continue")}
            </button>
          )}
          {notice && <div className="notice">{notice}</div>}
          {error && (
            <div className="error-box" role="alert">
              {error}
              <button className="icon-btn" onClick={() => setError(null)} aria-label={t("common.close")}>
                ✕
              </button>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send();
          }}
        >
          <textarea
            ref={inputRef}
            className="input"
            rows={2}
            value={draft}
            placeholder={t("chat.placeholder")}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send();
              }
            }}
            maxLength={4000}
          />
          {busy ? (
            <button type="button" className="btn ghost" onClick={() => abortRef.current?.abort()}>
              ■ {t("chat.stop")}
            </button>
          ) : (
            <button type="submit" className="btn primary" disabled={!draft.trim()}>
              {t("chat.send")}
            </button>
          )}
        </form>
      </section>

      {memoryOpen && (
        <MemoryPanel
          sessionId={id}
          memory={game.memory}
          onSaved={(memory) => setGame((g) => g && { ...g, memory })}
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

function MessageBubble(props: {
  m: Message;
  name: string;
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
    <div className={`bubble ${m.role}`}>
      <div className="bubble-name">{props.name}</div>
      {editing !== null ? (
        <div className="stack">
          <textarea className="input" rows={5} value={editing} onChange={(e) => props.onEdit(e.target.value)} autoFocus />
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
            <button className="chip" onClick={props.onRegenerate} title={t("chat.regenerate")}>
              ↻ <span>{t("chat.regenerate")}</span>
            </button>
          )}
          <button className="chip" onClick={() => props.onEdit(m.content)} title={t("chat.edit")}>
            ✎ <span>{t("chat.edit")}</span>
          </button>
          <button className="chip danger" onClick={props.onDelete} title={t("chat.deleteFrom")}>
            ✕ <span>{t("chat.deleteFrom")}</span>
          </button>
        </div>
      )}
    </div>
  );
}
