/** Quick or Deep analysis: one remembered choice, shared by every composer. */
import { useSyncExternalStore } from "react";

export type AnalysisMode = "quick" | "deep";

const KEY = "bella.analysisMode";
const listeners = new Set<() => void>();

function read(): AnalysisMode {
  try {
    return localStorage.getItem(KEY) === "deep" ? "deep" : "quick";
  } catch {
    return "quick";
  }
}

export function setAnalysisMode(mode: AnalysisMode): void {
  try {
    localStorage.setItem(KEY, mode);
  } catch {
    // Storage may be unavailable (private mode): the choice lasts for this page only.
  }
  current = mode;
  listeners.forEach((notify) => notify());
}

let current: AnalysisMode = read();

function subscribe(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

export function useAnalysisMode(): [AnalysisMode, (mode: AnalysisMode) => void] {
  const mode = useSyncExternalStore(subscribe, () => current, () => "quick" as AnalysisMode);
  return [mode, setAnalysisMode];
}
