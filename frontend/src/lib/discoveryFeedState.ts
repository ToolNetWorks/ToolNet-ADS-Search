import type { LocalSearchAd } from "@/types/api";

export const MAX_RECENTLY_SEEN_IDS = 150;
const RECENTLY_SEEN_STORAGE_KEY = "toolnet_discovery_seen_v1";

export function createDiscoverySeed(): string {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID().replace(/-/g, "").slice(0, 16);
  }
  return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`.slice(0, 16);
}

export function readRecentlySeenIds(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(RECENTLY_SEEN_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const valid = parsed
      .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
      .map((item) => item.trim());
    return valid.slice(-MAX_RECENTLY_SEEN_IDS);
  } catch {
    return [];
  }
}

export function appendRecentlySeenIds(existing: string[], newIds: string[]): string[] {
  const deduped: string[] = [];
  const seenSet = new Set<string>();

  for (const id of [...existing, ...newIds]) {
    const cleaned = id.trim();
    if (!cleaned || seenSet.has(cleaned)) continue;
    seenSet.add(cleaned);
    deduped.push(cleaned);
  }

  const bounded = deduped.slice(-MAX_RECENTLY_SEEN_IDS);
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(RECENTLY_SEEN_STORAGE_KEY, JSON.stringify(bounded));
    } catch {
      // Ignore private-mode / quota storage errors cleanly.
    }
  }
  return bounded;
}

export function mergeUniqueAds(prev: LocalSearchAd[], incoming: LocalSearchAd[]): LocalSearchAd[] {
  const merged = [...prev];
  const keys = new Set(prev.map((ad) => `${ad.platform}:${ad.library_id}`));
  for (const ad of incoming) {
    const key = `${ad.platform}:${ad.library_id}`;
    if (keys.has(key)) continue;
    keys.add(key);
    merged.push(ad);
  }
  return merged;
}
