import { motion } from "motion/react";
import type { ReactNode } from "react";

import { Mascot } from "./Mascot";

interface FullScreenStatusProps {
  title: string;
  description?: ReactNode;
  /** Shows the animated progress bar (omit for final states such as errors). */
  busy?: boolean;
  children?: ReactNode;
}

/** Centered full-page state for sign-in, the OIDC callback and the first load. */
export function FullScreenStatus({ title, description, busy = true, children }: FullScreenStatusProps) {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-background px-4">
      <motion.div
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35 }}
        className="flex w-full max-w-sm flex-col items-center gap-4 text-center"
        aria-busy={busy}
      >
        <div className="relative">
          <div aria-hidden="true" className="absolute inset-2 rounded-full bg-brand/15 blur-2xl" />
          <motion.div
            animate={busy ? { y: [0, -4, 0] } : undefined}
            transition={{ duration: 2.4, repeat: Infinity, ease: "easeInOut" }}
          >
            <Mascot size={96} className="size-24" priority />
          </motion.div>
        </div>
        <div className="space-y-1" role="status" aria-live="polite">
          <h1 className="text-lg font-semibold">{title}</h1>
          {description && <p className="text-sm text-muted-foreground">{description}</p>}
        </div>
        {busy && (
          <div className="h-1 w-40 overflow-hidden rounded-full bg-muted" aria-hidden="true">
            <motion.div
              className="h-full w-1/3 rounded-full bg-brand"
              animate={{ x: ["-100%", "300%"] }}
              transition={{ duration: 1.3, repeat: Infinity, ease: "easeInOut" }}
            />
          </div>
        )}
        {children}
      </motion.div>
    </div>
  );
}
