import { describe, expect, it } from "vitest";
import { parseDeepLink, tourWanted } from "./deeplink.ts";

describe("parseDeepLink", () => {
  it("reads frame, tracker and track", () => {
    expect(parseDeepLink("?recording=x&frame=383&tracker=B&track=7")).toEqual({ frame: 383, tracker: "b", track: 7 });
  });
  it("ignores anything that is not a plain non-negative integer or a or b", () => {
    expect(parseDeepLink("?frame=-1&track=1e3&tracker=c")).toEqual({});
    expect(parseDeepLink("?frame=12345678&track=&tracker=")).toEqual({});
    expect(parseDeepLink("")).toEqual({});
  });
});

describe("tourWanted", () => {
  it("opens the introduction on a bare address or when asked", () => {
    expect(tourWanted("", undefined, false)).toBe(true);
    expect(tourWanted("?check=update", undefined, false)).toBe(true);
    expect(tourWanted("?tour&renderer=2d", undefined, false)).toBe(true);
  });
  it.each(["recording=samples/radar.ssr", "producer=ws://localhost:8765/", "renderer=2d", "oit=0", "frame=3", "tracker=b", "track=1"])(
    "stays out of the way of ?%s", (query) => expect(tourWanted("?" + query, undefined, false)).toBe(false));
  it("never plays in a report, a widget or a frame", () => {
    expect(tourWanted("", "bundled", false)).toBe(false);
    expect(tourWanted("", undefined, true)).toBe(false);
  });
});
