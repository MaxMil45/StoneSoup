import type { Metadata } from "./frame.ts";
import { HistoryBuffer } from "./history.ts";

// The review buffer shared by the connection, playback, inspector and renderer.
export const history = new HistoryBuffer();

// Mutable viewer state. Modules assign to these fields instead of module-level variables.
export const state = {
  connected: false,
  selected: 1,
  sceneSeek: undefined as (typeof history.frames)[number] | undefined,
  following: false,
  trails: true,
  peaks: [] as number[],
  ukf: false,
  showTruth: true,
  showDetections: true,
  recorded: false,
  revision: 0,
  liveMetadata: {} as Metadata,
  fileMetadata: {} as Metadata,
  renderFailed: false,
  autoFit: true,
  metadataPending: true,
  labelChoice: undefined as boolean | undefined,
  speed: 1,
  cvdPalette: false,
  touring: false,
};
