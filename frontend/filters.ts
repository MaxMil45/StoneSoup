import { clean } from "./text.ts";

// Row byte 4 names the filter: 0 generic, 1 EKF, 2 UKF, 3 particle. A producer's metadata.filter_labels
// ({"3": "Bootstrap PF"}) names any code, and an unlabelled unknown code shows as FILTER n.
const filterNames: Record<number, string> = { 0: "GENERIC", 1: "EKF", 2: "UKF", 3: "PARTICLE" };
export function filterName(type: number, labels?: unknown) {
  const own = labels && typeof labels === "object" && !Array.isArray(labels)
    ? (labels as Record<string, unknown>)[type]
    : undefined;
  return (typeof own === "string" && clean(own, 24)) || filterNames[type] || "FILTER " + type;
}
