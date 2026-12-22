// Stable selections in a shared link: ?recording=samples/radar.ssr&frame=383&tracker=b&track=7
// frame is a zero-based index, tracker is a or b (b is the second tracker or the UKF), and track is a track ID.
export type DeepLink = { frame?: number; tracker?: "a" | "b"; track?: number };

export function parseDeepLink(search: string): DeepLink {
  const params = new URLSearchParams(search);
  const link: DeepLink = {};
  const frame = params.get("frame"), track = params.get("track"), tracker = params.get("tracker")?.toLowerCase();
  if (frame !== null && /^\d{1,7}$/.test(frame)) link.frame = Number(frame);
  if (track !== null && /^\d{1,10}$/.test(track)) link.track = Number(track);
  if (tracker === "a" || tracker === "b") link.tracker = tracker;
  return link;
}

// The introduction plays only for a bare address, so every link that names something opens exactly that.
const LINK_PARAMETERS = ["recording", "producer", "renderer", "oit", "frame", "tracker", "track"];
export function tourWanted(search: string, mode: string | undefined, embedded: boolean) {
  const params = new URLSearchParams(search);
  return !mode && !embedded && (params.has("tour") || !LINK_PARAMETERS.some((name) => params.has(name)));
}
