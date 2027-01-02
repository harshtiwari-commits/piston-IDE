/**
 * Browser-side persistence for the station screen (PRD §3.3, §5.4).
 *
 * - The station token + id live in localStorage so a page reload keeps the
 *   station signed in.
 * - Drafts kept locally are namespaced per station id
 *   (`cr:draft:{stationId}:{language}`) so one station's code never appears
 *   under another station on the same PC. At changeover (token revoked ->
 *   HTTP 401) every local draft is cleared.
 */

const TOKEN_KEY = "cr:station.token";
const STATION_ID_KEY = "cr:station.id";
const STATION_LABEL_KEY = "cr:station.label";
const DRAFT_PREFIX = "cr:draft:";

export interface LocalDraft {
  source: string;
  savedAt: string; // ISO timestamp of the last local write
}

export function saveToken(token: string, stationId: string, label: string): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(STATION_ID_KEY, stationId);
  localStorage.setItem(STATION_LABEL_KEY, label);
}

export function loadToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function loadStationId(): string | null {
  return localStorage.getItem(STATION_ID_KEY);
}

export function loadStationLabel(): string | null {
  return localStorage.getItem(STATION_LABEL_KEY);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(STATION_ID_KEY);
  localStorage.removeItem(STATION_LABEL_KEY);
}

function draftKey(stationId: string, language: string): string {
  return `${DRAFT_PREFIX}${stationId}:${language}`;
}

export function saveLocalDraft(stationId: string, language: string, source: string): void {
  const value: LocalDraft = { source, savedAt: new Date().toISOString() };
  try {
    localStorage.setItem(draftKey(stationId, language), JSON.stringify(value));
  } catch {
    // Storage full/blocked: the server draft is still the durable copy.
  }
}

export function loadLocalDraft(stationId: string, language: string): LocalDraft | null {
  try {
    const raw = localStorage.getItem(draftKey(stationId, language));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as LocalDraft;
    if (typeof parsed.source !== "string") return null;
    return parsed;
  } catch {
    return null;
  }
}

/** Remove every locally kept draft (all stations) — changeover (PRD §3.3). */
export function clearAllLocalDrafts(): void {
  const keys: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k && k.startsWith(DRAFT_PREFIX)) keys.push(k);
  }
  keys.forEach((k) => localStorage.removeItem(k));
}
