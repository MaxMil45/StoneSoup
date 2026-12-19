// Strips control and separator characters and truncates, so producer text cannot forge or flood the UI.
export function clean(value: string, length = 16) {
  return Array.from(value.replace(/[\p{C}\p{Zl}\p{Zp}]/gu, "").trim()).slice(0, length).join("");
}
