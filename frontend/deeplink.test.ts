import { describe, expect, it } from "vitest";
import { parseDeepLink } from "./deeplink.ts";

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
