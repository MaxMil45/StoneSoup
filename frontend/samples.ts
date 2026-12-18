/**
 * Determine which sample menu option values should remain visible given the
 * list of sample recordings bundled into the current build.
 *
 * When `bundled` is undefined (e.g. direct unit execution without Vite define),
 * every non-empty option is kept.
 */
export function filterSampleNames(
  optionValues: readonly string[],
  bundled: readonly string[] | undefined,
): { keep: Set<string>; showMenu: boolean } {
  const nonEmpty = optionValues.filter((v) => v.length > 0);
  if (bundled === undefined) {
    return { keep: new Set(nonEmpty), showMenu: nonEmpty.length > 0 };
  }
  const available = new Set(bundled);
  const keep = new Set(nonEmpty.filter((v) => available.has(v)));
  return { keep, showMenu: keep.size > 0 };
}
