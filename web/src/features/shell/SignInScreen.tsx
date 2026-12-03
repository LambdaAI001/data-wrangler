import { ArrowRightIcon, CodeIcon, ShieldCheckIcon, SparklesIcon } from "lucide-react";
import { motion } from "motion/react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { Mascot } from "./Mascot";

export const TAGLINE = "Ask questions about your data. Every number comes from code that ran on it.";

const POINTS = [
  { icon: SparklesIcon, text: "Plain-language questions over your spreadsheets and databases" },
  { icon: CodeIcon, text: "Every answer shows the code that produced it" },
  { icon: ShieldCheckIcon, text: "Personal data is masked before any AI model sees it" },
];

/** Branded landing for signed-out visitors: the human Bella, the promise, one sign-in button. */
export function SignInScreen({ onSignIn }: { onSignIn: () => Promise<void> }) {
  const [pending, setPending] = useState(false);

  async function signIn() {
    setPending(true);
    try {
      await onSignIn(); // redirects to Keycloak; only returns on failure
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="relative isolate flex min-h-dvh items-center overflow-hidden bg-background">
      <div
        aria-hidden="true"
        className="absolute inset-0 -z-10 bg-[radial-gradient(60rem_40rem_at_85%_-10%,color-mix(in_oklch,var(--brand)_22%,transparent),transparent_70%),radial-gradient(40rem_30rem_at_-10%_110%,color-mix(in_oklch,var(--brand-red)_10%,transparent),transparent_70%)]"
      />
      <div
        aria-hidden="true"
        className="absolute inset-0 -z-10 bg-[linear-gradient(to_right,var(--border)_1px,transparent_1px),linear-gradient(to_bottom,var(--border)_1px,transparent_1px)] mask-[radial-gradient(ellipse_at_center,black_20%,transparent_75%)] bg-size-[48px_48px] opacity-60"
      />

      <main className="mx-auto grid w-full max-w-6xl items-center gap-8 px-4 py-10 sm:px-8 lg:grid-cols-[1.05fr_1fr] lg:gap-12">
        <motion.section
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
          className="order-2 space-y-7 lg:order-1"
        >
          <div className="flex items-center gap-2.5">
            <span className="text-sm font-semibold tracking-[0.18em] text-brand uppercase">
              Britam
            </span>
            <span className="size-1.5 rounded-full bg-brand-red" aria-hidden="true" />
            <span className="text-sm font-medium text-muted-foreground">AI Data Analyst</span>
          </div>

          <div className="space-y-4">
            <h1 className="text-5xl font-semibold tracking-tight text-foreground sm:text-6xl">
              Meet Bella<span className="text-brand-red">.</span>
            </h1>
            <p className="max-w-lg text-lg text-pretty text-muted-foreground sm:text-xl">{TAGLINE}</p>
          </div>

          <ul className="space-y-3">
            {POINTS.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-center gap-3 text-sm text-foreground/85">
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
                  <Icon className="size-4" aria-hidden="true" />
                </span>
                {text}
              </li>
            ))}
          </ul>

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <Button
              size="lg"
              className="h-11 px-5 text-base shadow-lg shadow-brand/20"
              onClick={() => void signIn()}
              disabled={pending}
            >
              {pending ? <Spinner /> : null}
              Sign in with Britam SSO
              {!pending && <ArrowRightIcon data-icon="inline-end" />}
            </Button>
            <p className="text-xs text-muted-foreground">Use your Britam work account.</p>
          </div>
        </motion.section>

        <motion.div
          initial={{ opacity: 0, scale: 0.96 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1], delay: 0.05 }}
          className="relative order-1 mx-auto w-full max-w-60 sm:max-w-sm lg:order-2 lg:max-w-lg"
        >
          <div
            aria-hidden="true"
            className="absolute inset-[8%] -z-10 rounded-full bg-brand/15 blur-3xl"
          />
          {/* The artwork's Britam wordmark is dark blue: give it a light backdrop in dark mode. */}
          <div
            aria-hidden="true"
            className="absolute inset-[1%] -z-10 hidden rounded-full dark:block dark:bg-[radial-gradient(closest-side,oklch(0.95_0.015_255)_72%,oklch(0.95_0.015_255/0))]"
          />
          <Mascot
            kind="human"
            size={512}
            priority
            className="aspect-square w-full"
            alt="Bella, Britam's AI assistant, waving hello"
          />
        </motion.div>
      </main>
    </div>
  );
}
