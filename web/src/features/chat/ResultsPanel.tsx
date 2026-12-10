import { ChartColumnIcon, CodeIcon, TerminalSquareIcon, XIcon } from "lucide-react";
import { lazy, Suspense } from "react";

import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ModelViewSwitch } from "@/features/privacy/ModelView";
import { cn } from "@/lib/utils";

import { ArtifactViewer } from "./ArtifactViewer";
import { codeSteps, focusFirst, type PanelState, type PanelTab } from "./panel";
import { CodeFallback, OutputBlock } from "./StepTimeline";
import { codeOf, describeStep, savedTablesOf, stepMadeChart } from "./turn";

const CodeView = lazy(() => import("./CodeView"));

interface ResultsBodyProps {
  state: PanelState;
  onChange: (state: PanelState) => void;
}

function EmptyTab({ children }: { children: React.ReactNode }) {
  return <p className="py-10 text-center text-sm text-muted-foreground">{children}</p>;
}

function ResultsBody({ state, onChange }: ResultsBodyProps) {
  const steps = focusFirst(codeSteps(state.steps), (s) => s.callId === state.focusCallId);
  const [focusArtifact, ...otherArtifacts] = focusFirst(
    state.artifacts,
    (a) => a.id === state.focusArtifactId,
  );

  return (
    <Tabs
      value={state.tab}
      onValueChange={(tab) => onChange({ ...state, tab: tab as PanelTab })}
      className="flex min-h-0 flex-1 flex-col"
    >
      <TabsList className="mx-4 mt-1 shrink-0">
        <TabsTrigger value="chart">
          <ChartColumnIcon aria-hidden="true" /> Chart
        </TabsTrigger>
        <TabsTrigger value="code">
          <CodeIcon aria-hidden="true" /> Code
        </TabsTrigger>
        <TabsTrigger value="output">
          <TerminalSquareIcon aria-hidden="true" /> Output
        </TabsTrigger>
      </TabsList>
      <ScrollArea className="min-h-0 flex-1">
        <div className="space-y-4 p-4">
          <TabsContent value="chart" className="mt-0 space-y-4">
            {focusArtifact ? (
              <>
                <ArtifactViewer key={focusArtifact.id} artifactId={focusArtifact.id} mode="panel" />
                {otherArtifacts.length > 0 && (
                  <div className="space-y-2">
                    <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                      Other charts in this answer
                    </h3>
                    <div className="grid grid-cols-2 gap-2">
                      {otherArtifacts.map((a) => (
                        <ArtifactViewer
                          key={a.id}
                          artifactId={a.id}
                          onOpen={() => onChange({ ...state, tab: "chart", focusArtifactId: a.id })}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <EmptyTab>This answer has no chart.</EmptyTab>
            )}
          </TabsContent>
          <TabsContent value="code" className="mt-0 space-y-4">
            {steps.length === 0 && <EmptyTab>No code ran for this answer.</EmptyTab>}
            {steps.map((step, index) => {
              const code = codeOf(step);
              const { title, detail } = describeStep(step, stepMadeChart(step, state.artifacts), savedTablesOf(step));
              return (
                <section key={step.callId} className="space-y-2" aria-label={title}>
                  <h3 className="flex items-center gap-2 text-sm font-medium">
                    <span className="text-muted-foreground">Step {index + 1}</span>
                    {title}
                    {detail && <span className="text-xs font-normal text-muted-foreground">({detail})</span>}
                  </h3>
                  {code && (
                    <Suspense fallback={<CodeFallback />}>
                      <CodeView code={code} />
                    </Suspense>
                  )}
                </section>
              );
            })}
          </TabsContent>
          <TabsContent value="output" className="mt-0 space-y-4">
            {steps.length === 0 && <EmptyTab>No code ran for this answer.</EmptyTab>}
            {steps.map((step, index) => (
              <section key={step.callId} className="space-y-2">
                <h3 className="text-sm font-medium">
                  <span className="text-muted-foreground">Step {index + 1}</span>{" "}
                  {describeStep(step, stepMadeChart(step, state.artifacts), savedTablesOf(step)).title}
                </h3>
                <ModelViewSwitch modelOutput={step.modelOutput}>
                  <OutputBlock output={step.output ?? ""} failed={step.status === "failed"} />
                </ModelViewSwitch>
              </section>
            ))}
          </TabsContent>
        </div>
      </ScrollArea>
    </Tabs>
  );
}

export interface ResultsPanelProps {
  state: PanelState;
  onChange: (state: PanelState) => void;
  onClose: () => void;
  className?: string;
}

/** The right-hand side panel (wide screens): chart, code and output for one answer. */
export function ResultsPanel({ state, onChange, onClose, className }: ResultsPanelProps) {
  return (
    <aside
      aria-label="Results"
      className={cn("flex h-full min-h-0 flex-col border-l bg-background", className)}
    >
      <div className="flex h-12 shrink-0 items-center justify-between px-4">
        <h2 className="text-sm font-semibold">Results</h2>
        <Button type="button" variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close results panel">
          <XIcon />
        </Button>
      </div>
      <ResultsBody state={state} onChange={onChange} />
    </aside>
  );
}

/** The same content as a sheet, for narrow screens. */
export function ResultsSheet({
  state,
  onChange,
  onClose,
}: Omit<ResultsPanelProps, "className" | "state"> & { state: PanelState | null }) {
  return (
    <Sheet open={state !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" className="gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-full">
        <SheetHeader className="h-12 justify-center px-4 py-0">
          <SheetTitle className="text-sm">Results</SheetTitle>
          <SheetDescription className="sr-only">Chart, code and output for this answer.</SheetDescription>
        </SheetHeader>
        {state && <ResultsBody state={state} onChange={onChange} />}
      </SheetContent>
    </Sheet>
  );
}
