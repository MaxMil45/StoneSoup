// Optional sensor markers from producer metadata. Position only: no range, orientation or field of view is
// invented, so coverage volumes wait until a producer supplies measured geometry.
export type Sensor = { x: number; y: number; z: number; name?: string };

const MAX_SENSORS = 8;

function position(raw: unknown): [number, number, number] | undefined {
  if (!Array.isArray(raw) || raw.length !== 3 || !raw.every((v) => typeof v === "number" && Number.isFinite(v)))
    return;
  return [raw[0], raw[1], raw[2]];
}

// Accepts metadata.sensors: [{position_enu_m: [east, north, up], name?}] and, for older recordings,
// metadata.measurement_model.sensor_enu_m. An invalid entry is skipped.
export function parseSensors(metadata: unknown): Sensor[] {
  if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) return [];
  const { sensors, measurement_model: model } = metadata as Record<string, unknown>;
  const out: Sensor[] = [];
  if (Array.isArray(sensors)) {
    for (const item of sensors.slice(0, MAX_SENSORS)) {
      if (!item || typeof item !== "object" || Array.isArray(item)) continue;
      const p = position((item as Record<string, unknown>).position_enu_m);
      const name = (item as Record<string, unknown>).name;
      if (p) out.push({ x: p[0], y: p[1], z: p[2], name: typeof name === "string" ? name : undefined });
    }
    if (out.length) return out;
  }
  if (model && typeof model === "object" && !Array.isArray(model)) {
    const p = position((model as Record<string, unknown>).sensor_enu_m);
    if (p) out.push({ x: p[0], y: p[1], z: p[2] });
  }
  return out;
}
