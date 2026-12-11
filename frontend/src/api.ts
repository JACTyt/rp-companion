export type Lang = "en" | "uk" | "ru";

export const MOODS = ["calm", "romantic", "cheerful", "tense", "action", "sad", "mysterious", "eerie", "epic"] as const;
export type Mood = (typeof MOODS)[number];

export interface MusicLibrary {
  moods: Mood[];
  tracks: Record<Mood, string[]>;
}

export interface ScenarioSummary {
  id: string;
  name: string;
  tagline: string;
  tags: string[];
  content_rating: "sfw" | "nsfw";
  age: number;
  bundled: boolean;
  edited: boolean;
  portrait_url: string | null;
  portrait_pending: boolean;
  style: string;
  saves: number;
  last_session_id: number | null;
  images: number;
}

export interface SessionSummary {
  id: number;
  player_name: string;
  language: Lang;
  mood: Mood;
  messages: number;
  updated_at: string;
}

export interface RecentSession extends SessionSummary {
  scenario_id: string;
  character_name: string;
  portrait_url: string | null;
  last_message: string;
  last_role: "user" | "assistant" | null;
}

export interface GalleryImage extends SceneImage {
  is_reference: boolean;
  created_at: string;
}

export interface ScenarioDetail extends ScenarioSummary {
  description: string;
  personality: string;
  scenario: string;
  player_role: { default_name: string; summary: string };
  first_mes: string;
  sessions: SessionSummary[];
}

export interface Message {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export const SHOTS = ["selfie", "closeup", "medium", "full", "wide", "place"] as const;
export type Shot = (typeof SHOTS)[number];

export interface SceneImage {
  id: number;
  kind: "portrait" | "scene";
  shot: Shot | "";
  checkpoint: string;
  negative_editable: string;
  negative_locked: string;
  status: "queued" | "running" | "done" | "failed";
  error: string | null;
  prompt: string;
  negative: string;
  blurred: boolean;
  after_message_id: number | null;
  session_id: number | null;
  url: string | null;
}

export interface Memory {
  summary: string;
  facts: string[];
}

export interface GameState {
  id: number;
  scenario_id: string;
  player_name: string;
  language: Lang;
  character: { name: string; portrait_url: string | null };
  mood: Mood;
  messages: Message[];
  images: SceneImage[];
  memory: Memory;
  setup: ChatSetup;
}

/** The story setup this chat plays with; `custom` lists fields rewritten for this chat only. */
export interface ChatSetup {
  scenario: string;
  description: string;
  personality: string;
  custom: ("scenario" | "description" | "personality")[];
}

export type StoryField = "name" | "tagline" | "description" | "personality" | "scenario" | "first_mes" | "player_role_summary";

export interface Settings {
  language: Lang;
  llm_model: string;
  style: "auto" | "realistic" | "anime";
  checkpoint_realistic: string;
  checkpoint_anime: string;
  auto_images: boolean;
  nsfw: boolean;
  unload_llm_for_images: boolean;
  context_tokens: number;
}

export interface Health {
  llm: { ok: boolean; model: string; model_available: boolean; error?: string };
  comfyui: { ok: boolean };
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string | undefined,
    message: string,
    public data: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : undefined;
  const res = await fetch(`/api${path}`, { ...init, headers: { ...headers, ...init.headers } });
  if (!res.ok) {
    let body: { detail?: unknown } = {};
    try {
      body = await res.json();
    } catch {
      /* non-JSON error */
    }
    const d = body.detail;
    if (d && typeof d === "object" && !Array.isArray(d)) {
      const obj = d as Record<string, unknown>;
      throw new ApiError(res.status, obj.code as string, String(obj.detail ?? res.statusText), obj);
    }
    throw new ApiError(res.status, undefined, typeof d === "string" ? d : res.statusText);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  scenarios: (lang: Lang) => request<ScenarioSummary[]>(`/scenarios?lang=${lang}`),
  scenario: (id: string, lang: Lang) => request<ScenarioDetail>(`/scenarios/${encodeURIComponent(id)}?lang=${lang}`),
  importScenario: (file: File, extra: { age?: number; content_rating?: string } = {}) => {
    const fd = new FormData();
    fd.append("file", file);
    if (extra.age !== undefined) fd.append("age", String(extra.age));
    if (extra.content_rating) fd.append("content_rating", extra.content_rating);
    return request<ScenarioSummary>("/scenarios/import", { method: "POST", body: fd });
  },
  editScenario: (id: string, lang: Lang, fields: Partial<Record<StoryField, string>>) =>
    request<ScenarioDetail>(`/scenarios/${encodeURIComponent(id)}`, json("PUT", { lang, fields })),
  restoreScenario: (id: string, lang: Lang) =>
    request<ScenarioDetail>(`/scenarios/${encodeURIComponent(id)}/restore?lang=${lang}`, { method: "POST" }),
  saveSetup: (id: number, setup: Omit<ChatSetup, "custom">) => request<ChatSetup>(`/sessions/${id}/setup`, json("PUT", setup)),
  deleteScenario: (id: string) => request<void>(`/scenarios/${encodeURIComponent(id)}`, { method: "DELETE" }),
  regeneratePortrait: (id: string) => request<SceneImage>(`/scenarios/${encodeURIComponent(id)}/portrait`, { method: "POST" }),
  gallery: (id: string) => request<GalleryImage[]>(`/scenarios/${encodeURIComponent(id)}/gallery`),
  setReference: (id: string, imageId: number) =>
    request<ScenarioSummary>(`/scenarios/${encodeURIComponent(id)}/reference/${imageId}`, { method: "POST" }),
  recentSessions: () => request<RecentSession[]>("/sessions"),

  startSession: (scenario_id: string, player_name: string, language: Lang) =>
    request<GameState>("/sessions", json("POST", { scenario_id, player_name, language })),
  session: (id: number) => request<GameState>(`/sessions/${id}`),
  deleteSession: (id: number) => request<void>(`/sessions/${id}`, { method: "DELETE" }),
  editMessage: (id: number, content: string) => request<Message>(`/messages/${id}`, json("PATCH", { content })),
  deleteFrom: (id: number) => request<void>(`/messages/${id}`, { method: "DELETE" }),
  saveMemory: (id: number, memory: Memory) => request<Memory>(`/sessions/${id}/memory`, json("PUT", memory)),
  summarize: (id: number) => request<Memory>(`/sessions/${id}/memory/summarize`, { method: "POST" }),
  improve: (id: number, text: string) => request<{ text: string }>(`/sessions/${id}/improve`, json("POST", { text })),
  music: () => request<MusicLibrary>("/music"),

  requestScene: (sessionId: number, shot?: Shot) => request<SceneImage>(`/sessions/${sessionId}/images`, json("POST", { shot })),
  image: (id: number) => request<SceneImage>(`/images/${id}`),
  regenerateImage: (id: number, prompt?: string, checkpoint?: string, negative?: string) =>
    request<SceneImage>(`/images/${id}/regenerate`, json("POST", { prompt, checkpoint, negative })),
  checkpoints: () => request<string[]>("/images/checkpoints"),

  settings: () => request<Settings>("/settings"),
  saveSettings: (patch: Partial<Settings> & { confirm_adult?: boolean }) => request<Settings>("/settings", json("PUT", patch)),
  models: () => request<string[]>("/llm/models"),
  health: () => request<Health>("/health"),
};

export type TurnEvent =
  | { event: "user"; data: Message }
  | { event: "token"; data: { text: string } }
  | { event: "done"; data: Message }
  | { event: "mood"; data: { mood: Mood } }
  | { event: "image"; data: SceneImage }
  | { event: "error"; data: { detail: string } }
  | { event: "end"; data: Record<string, never> };

/** POST that returns Server-Sent Events. EventSource only supports GET, so parse the stream by hand. */
export async function streamTurn(path: string, body: unknown, onEvent: (e: TurnEvent) => void, signal?: AbortSignal): Promise<void> {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* ignore */
    }
    onEvent({ event: "error", data: { detail } });
    return;
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value.replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      try {
        onEvent({ event, data: JSON.parse(data.join("\n") || "{}") } as TurnEvent);
      } catch {
        /* malformed event */
      }
    }
  }
}
