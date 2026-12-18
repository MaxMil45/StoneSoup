import { state } from "./state.ts";

export const el = (id: string) => document.getElementById(id)!;
export const button = (id: string) => el(id) as HTMLButtonElement;
export const canvas = document.querySelector("canvas")!;
export const pick = el("pick") as HTMLSelectElement;
export const slider = document.querySelector<HTMLInputElement>("input[type=range]")!;

export function showFailure(reason: string) {
  state.renderFailed = true;
  el("notice").textContent = reason + " · Reload to retry";
  el("notice").hidden = false;
}
