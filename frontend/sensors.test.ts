import { describe, expect, it } from "vitest";
import { parseSensors } from "./sensors.ts";

describe("parseSensors", () => {
  it("reads the radar recording's measurement model position", () => {
    expect(parseSensors({ measurement_model: { sensor_enu_m: [2200, 400, 0], noise_std: {} } })).toEqual([
      { x: 2200, y: 400, z: 0 },
    ]);
  });
  it("prefers an explicit sensors list and keeps names", () => {
    const s = parseSensors({ sensors: [{ position_enu_m: [1, 2, 3], name: "A" }], measurement_model: { sensor_enu_m: [9, 9, 9] } });
    expect(s).toEqual([{ x: 1, y: 2, z: 3, name: "A" }]);
  });
  it("invents nothing from missing or malformed geometry", () => {
    for (const m of [undefined, null, [], {}, { sensors: [{}] }, { sensors: [{ position_enu_m: [1, 2] }] },
      { sensors: [{ position_enu_m: [1, NaN, 0] }] }, { measurement_model: { sensor_enu_m: "x" } },
      { sensors: [{ position_enu_m: [0, 0, 0], range_m: 5 }].slice(1) }])
      expect(parseSensors(m)).toEqual([]);
  });
  it("ignores range, orientation and field of view fields", () => {
    const [s] = parseSensors({ sensors: [{ position_enu_m: [0, 0, 0], range_m: 100, fov_deg: 30 }] });
    expect(Object.keys(s).sort()).toEqual(["name", "x", "y", "z"]);
  });
  it("caps the count", () => {
    const many = Array.from({ length: 20 }, (_, i) => ({ position_enu_m: [i, 0, 0] }));
    expect(parseSensors({ sensors: many })).toHaveLength(8);
  });
});
