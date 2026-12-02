import { ui } from "../ui";

/** One tool call: the code the agent ran and what it printed, collapsed by default. */

interface Props {
  tool: string;
  args: Record<string, unknown>;
  output?: string;
  isError?: boolean;
  running?: boolean;
}

const LABELS: Record<string, string> = {
  list_datasets: "Looked up the datasets",
  describe_dataset: "Inspected a dataset",
  run_python: "Ran code",
};

const PRE =
  "m-0 overflow-x-auto border-t border-stone-200 px-2.5 py-2 font-mono text-sm dark:border-stone-700";

export function ToolCallView({ tool, args, output, isError, running }: Props) {
  const code = typeof args.code === "string" ? args.code : null;
  const label = LABELS[tool] ?? tool;
  const status = running ? "running…" : isError ? "failed, retried" : "";
  return (
    <details className={`my-2 rounded-lg border ${isError ? "border-red-400 dark:border-red-700" : "border-stone-200 dark:border-stone-700"}`}>
      <summary className={`cursor-pointer px-2.5 py-1 text-sm ${ui.muted}`}>
        {label}
        {typeof args.dataset === "string" && `: ${args.dataset}`}
        {status && <span> ({status})</span>}
      </summary>
      {code && <pre className={PRE}>{code}</pre>}
      {output && <pre className={`${PRE} whitespace-pre-wrap`}>{output}</pre>}
    </details>
  );
}
