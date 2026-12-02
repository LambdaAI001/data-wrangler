import { createContext, useContext } from "react";

import type { ArtifactRef, Step } from "./turn";

export type PanelTab = "chart" | "code" | "output";

/** What the results panel shows: one answer's steps and charts, focused on one of them. */
export interface PanelState {
  /** The answer this belongs to (message id, or "live"). */
  key: string;
  steps: Step[];
  artifacts: ArtifactRef[];
  tab: PanelTab;
  focusCallId?: string;
  focusArtifactId?: string;
}

export const PanelContext = createContext<(state: PanelState) => void>(() => undefined);

export function useOpenPanel(): (state: PanelState) => void {
  return useContext(PanelContext);
}

/** Steps worth showing in the Code and Output tabs (the ones that ran code). */
export function codeSteps(steps: readonly Step[]): Step[] {
  return steps.filter((s) => s.tool === "run_python");
}

/** Put the focused item first, keeping the others in order. */
export function focusFirst<T>(items: readonly T[], isFocused: (item: T) => boolean): T[] {
  const focused = items.filter(isFocused);
  return [...focused, ...items.filter((item) => !isFocused(item))];
}
