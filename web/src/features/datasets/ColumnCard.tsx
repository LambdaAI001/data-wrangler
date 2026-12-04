/** One column of a dataset profile: type, missing values, distinct values, flags. */
import type { ProfileColumn } from "@/api/types";
import { Progress } from "@/components/ui/progress";
import { PersonalDataBadge } from "@/features/privacy/PersonalData";

import { ColumnNote } from "./ColumnNote";
import { dtypeMeta, formatShare } from "./format";

interface ColumnCardProps {
  column: ProfileColumn;
  rowCount: number;
  note?: string;
  /** Absent when the viewer can't edit descriptions. */
  onSaveNote?: (text: string) => Promise<void>;
}

export function ColumnCard({ column: c, rowCount, note = "", onSaveNote }: ColumnCardProps) {
  const meta = dtypeMeta(c.dtype);
  const missingShare = rowCount > 0 ? c.null_count / rowCount : 0;
  return (
    <div className="flex h-full flex-col gap-3 rounded-xl border bg-card p-4">
      <div className="flex items-start gap-2.5">
        <span
          className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-secondary text-secondary-foreground"
          title={meta.label}
        >
          <meta.icon className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium" title={c.name}>
            {c.name}
          </p>
          <p className="text-xs text-muted-foreground">
            {meta.label} · <code className="font-mono">{c.dtype}</code>
          </p>
        </div>
      </div>
      <ColumnNote column={c.name} note={note} onSave={onSaveNote} />
      {c.pii && <PersonalDataBadge type={c.pii} />}
      <dl className="grid grid-cols-2 gap-2 text-xs">
        <div>
          <dt className="text-muted-foreground">Missing</dt>
          <dd className="font-medium tabular-nums">
            {c.null_count.toLocaleString()}
            {c.null_count > 0 && (
              <span className="font-normal text-muted-foreground"> ({formatShare(missingShare)})</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Distinct</dt>
          <dd className="font-medium tabular-nums">{c.unique_count.toLocaleString()}</dd>
        </div>
      </dl>
      {/* An empty bar reads as a loader that never started; "Missing 0" says it already. */}
      {c.null_count > 0 && (
        <Progress
          value={Math.min(100, missingShare * 100)}
          aria-label={`${c.name}: ${formatShare(missingShare)} missing`}
          className="*:data-[slot=progress-indicator]:bg-chart-3"
        />
      )}
      {c.non_numeric_values && c.non_numeric_values.length > 0 && (
        <p className="rounded-md bg-chart-3/10 px-2.5 py-2 text-xs text-foreground">
          Mostly numbers stored as text. Non-numeric codes:{" "}
          {c.non_numeric_values.map((v, i) => (
            <span key={v}>
              {i > 0 && ", "}
              <code className="rounded bg-background/70 px-1 font-mono">{v}</code>
            </span>
          ))}
        </p>
      )}
    </div>
  );
}
