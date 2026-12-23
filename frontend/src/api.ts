// SPDX-License-Identifier: GPL-3.0-or-later
// Typed wrappers around the OpenStationManager REST API.

export type SlotType = "song" | "jingle" | "sting" | "advert" | "series" | "news" | "traffic" | "file" | "show";
export const SLOT_TYPES: SlotType[] = ["song", "jingle", "sting", "advert", "series", "news", "traffic", "file", "show"];
export const MEDIA_KINDS = ["song", "jingle", "sting", "advert", "programme", "other"] as const;

export interface NowItem {
  entry_id: number | null;
  type: string;
  type_code: string;
  category: string;
  title: string;
  artist: string;
  album: string;
  year: string;
  isrc: string;
  track_id: string;
  media_id: number | null;
  duration: number;
  start: string;
  start_unix: number;
  artwork: string;
  hard: boolean;
  status: string;
}

export interface Episode {
  id: number;
  title: string;
  duration: number;
  last_played: string | null;
}

export interface Series {
  name: string;
  episodes: number;
  last: Episode | null;
  next: Episode | null;
  next_is_manual: boolean;
}

export interface FillerPool {
  kind: string;
  category: string;
}

export interface BlockItem {
  id?: number;
  slot_type: SlotType;
  category: string;
  media_id: number | null;
  start_min: number | null;
  note: string;
}

export interface BlockSlot {
  id?: number;
  weekday: number;
  start_min: number;
  duration_min: number;
}

export interface Block {
  id: number;
  name: string;
  color: string;
  fill_with_repeat: boolean;
  filler: FillerPool[];
  items: BlockItem[];
  slots: BlockSlot[];
}

export interface FillerSettings {
  pools: FillerPool[];
  fallback_song_category: string;
  min_gap_s: number;
}

export interface TopOfHour {
  enabled: boolean;
  media_id: number | null;
  media: { id: number; kind: string; title: string; artist: string; duration: number; available: boolean } | null;
  next_top: string;
}

export interface NowPlaying {
  station: string;
  now: NowItem | null;
  next: NowItem[];
  server_time?: string;
  icy?: string;
}

export interface Status {
  version: string;
  station: string;
  liquidsoap: boolean;
  last_error: string;
  last_push: string;
  source_connected: boolean;
  listeners: number;
  bytes_in: number;
  stream_url: string;
  server_time: string;
}

export interface Media {
  id: number;
  file: string;
  path: string;
  kind: string;
  category: string;
  title: string;
  artist: string;
  album: string;
  year: string;
  isrc: string;
  external_id: string;
  track_id: string;
  duration: number;
  cue_in: number;
  cue_out: number;
  intro: number;
  has_art: boolean;
  enabled: boolean;
  missing: boolean;
  play_count: number;
  last_played: string | null;
}

export interface Category {
  kind: string;
  category: string;
  count: number;
}

export interface ClockItem {
  id?: number;
  slot_type: SlotType;
  category: string;
  media_id: number | null;
  hard_minute: number | null;
  note: string;
}

export interface Clock {
  id: number;
  name: string;
  color: string;
  fill_with_repeat: boolean;
  items: ClockItem[];
}

export interface GridCell {
  weekday: number;
  hour: number;
  clock_id: number | null;
}

export interface LogEntry {
  id: number;
  air_hour: string;
  position: number;
  slot_type: SlotType;
  type_code: string;
  category: string;
  media_id: number | null;
  track_id: string;
  planned_start: string;
  started_at: string | null;
  duration: number;
  hard: boolean;
  status: string;
  title: string;
  artist: string;
  note: string;
  has_art: boolean;
}

export interface BulletinFile {
  file: string;
  modified: string;
  age_s: number;
  duration: number;
}

export interface BulletinKind {
  folder: string;
  max_age_min: number;
  current: BulletinFile | null;
  files: BulletinFile[];
}

export interface Bulletins {
  news: BulletinKind;
  traffic: BulletinKind;
  sources: BulletinSource[];
}

export interface BulletinSource {
  kind: string;
  url: string;
  interval_s: number;
  origin?: "config" | "web";
  last?: string;
}

export interface BulletinBedIn {
  enabled: boolean;
  media_id: number | null;
  lead_in_s: number;
  level_pct: number;
  tail_s: number;
}

export interface BulletinBed extends BulletinBedIn {
  media: { id: number; kind: string; title: string; artist: string; duration: number; available: boolean } | null;
  ffmpeg: boolean;
  status: string;
}

export interface MetadataPreview {
  icy: string;
  fields: Record<string, string>;
  track_info: { status: string; "@": number; type: string; id: string }[];
  metaint: number;
  config: Record<string, unknown>;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
  }
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

const qs = (params: Record<string, string | number | undefined>) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") u.set(k, String(v));
  const s = u.toString();
  return s ? `?${s}` : "";
};

export const api = {
  status: () => request<Status>("GET", "/api/status"),
  nowPlaying: () => request<NowPlaying>("GET", "/api/nowplaying"),
  skip: () => request<{ ok: boolean }>("POST", "/api/playout/skip"),
  metadata: () => request<MetadataPreview>("GET", "/api/metadata"),

  media: (p: { kind?: string; category?: string; q?: string; limit?: number; offset?: number }) =>
    request<{ total: number; items: Media[] }>("GET", `/api/media${qs(p)}`),
  categories: () => request<Category[]>("GET", "/api/media/categories"),
  patchMedia: (id: number, patch: Partial<Media>) => request<Media>("PATCH", `/api/media/${id}`, patch),
  scan: () => request<Record<string, number>>("POST", "/api/media/scan"),
  upload: (file: File, kind: string, category: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", kind);
    fd.append("category", category);
    return request<Media>("POST", "/api/media/upload", fd);
  },

  clocks: () => request<Clock[]>("GET", "/api/clocks"),
  createClock: (c: Omit<Clock, "id">) => request<Clock>("POST", "/api/clocks", c),
  updateClock: (c: Clock) => request<Clock>("PUT", `/api/clocks/${c.id}`, c),
  deleteClock: (id: number) => request<{ ok: boolean }>("DELETE", `/api/clocks/${id}`),
  grid: () => request<GridCell[]>("GET", "/api/grid"),
  putGrid: (cells: GridCell[]) => request<GridCell[]>("PUT", "/api/grid", cells),
  series: () => request<Series[]>("GET", "/api/series"),
  episodes: (name: string) => request<Episode[]>("GET", `/api/series/${encodeURIComponent(name)}/episodes`),
  setNextEpisode: (series: string, media_id: number | null) =>
    request<{ series: string; next: Episode | null }>("PUT", "/api/series/next", { series, media_id }),
  blocks: () => request<Block[]>("GET", "/api/blocks"),
  createBlock: (b: Omit<Block, "id">) => request<Block>("POST", "/api/blocks", b),
  updateBlock: (b: Block) => request<Block>("PUT", `/api/blocks/${b.id}`, b),
  deleteBlock: (id: number) => request<{ ok: boolean }>("DELETE", `/api/blocks/${id}`),
  filler: () => request<FillerSettings>("GET", "/api/settings/filler"),
  putFiller: (pools: FillerPool[]) => request<FillerSettings>("PUT", "/api/settings/filler", { pools }),
  topOfHour: () => request<TopOfHour>("GET", "/api/settings/top-of-hour"),
  putTopOfHour: (v: { enabled: boolean; media_id: number | null }) =>
    request<TopOfHour>("PUT", "/api/settings/top-of-hour", v),

  log: (hour: string, hours = 1) => request<{ hour: string; entries: LogEntry[] }>("GET", `/api/log${qs({ hour, hours })}`),
  generate: (hour: string) => request<{ entries: LogEntry[] }>("POST", "/api/log/generate", { hour }),
  insert: (p: { hour: string; position: number; slot_type: string; media_id?: number }) =>
    request<{ ok: boolean }>("POST", "/api/log/insert", p),
  removeEntry: (id: number) => request<{ ok: boolean }>("DELETE", `/api/log/entries/${id}`),
  reorder: (hour: string, ids: number[]) => request<{ ok: boolean }>("POST", "/api/log/reorder", { hour, ids }),
  history: (limit = 50) => request<LogEntry[]>("GET", `/api/log/history${qs({ limit })}`),

  bulletins: () => request<Bulletins>("GET", "/api/bulletins"),
  uploadBulletin: (kind: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ ok: boolean; file: string }>("POST", `/api/bulletins/${kind}/upload`, fd);
  },
  fetchBulletins: () => request<unknown[]>("POST", "/api/bulletins/fetch"),
  putBulletinSources: (sources: BulletinSource[]) =>
    request<Bulletins>("PUT", "/api/bulletins/sources",
      sources.map((s) => ({ kind: s.kind, url: s.url, interval_s: s.interval_s }))),
  bulletinBed: (kind: string) => request<BulletinBed>("GET", `/api/bulletins/${kind}/bed`),
  putBulletinBed: (kind: string, v: BulletinBedIn) => request<BulletinBed>("PUT", `/api/bulletins/${kind}/bed`, v),
};
