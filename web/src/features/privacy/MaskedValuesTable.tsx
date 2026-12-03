/** Every value masked in one answer: what it was, what the AI saw instead, and why. */
import type { MaskedValue, PrivacyPolicy } from "@/api/types";

import { entityLabel } from "./policy";

/** "Column scan · claims.insured_name", "Name recognition", "Pattern match". */
export function methodLabel(value: Pick<MaskedValue, "method" | "detail">): string {
  if (value.method === "column") return value.detail ? `Column scan · ${value.detail}` : "Column scan";
  if (value.method === "name_recognition") return "Name recognition";
  return "Pattern match";
}

export function MaskedValuesTable({
  values,
  policy,
}: {
  values: readonly MaskedValue[];
  policy: PrivacyPolicy | undefined;
}) {
  return (
    <div className="max-h-80 overflow-auto rounded-lg border bg-background">
      <table className="w-full border-collapse text-left text-xs">
        <caption className="sr-only">Personal data masked before reaching the AI model</caption>
        <thead className="sticky top-0 bg-muted/80 text-muted-foreground backdrop-blur">
          <tr>
            <th scope="col" className="px-2.5 py-1.5 font-medium">Found</th>
            <th scope="col" className="px-2.5 py-1.5 font-medium">AI saw</th>
            <th scope="col" className="px-2.5 py-1.5 font-medium">Type</th>
            <th scope="col" className="px-2.5 py-1.5 font-medium">How it was found</th>
            <th scope="col" className="px-2.5 py-1.5 text-right font-medium">Confidence</th>
          </tr>
        </thead>
        <tbody>
          {values.map((value) => (
            <tr key={value.token} className="border-t align-top">
              <td className="px-2.5 py-1.5 font-medium whitespace-nowrap">{value.value}</td>
              <td className="px-2.5 py-1.5 whitespace-nowrap">
                <code className="rounded bg-emerald-600/10 px-1 py-0.5 font-mono text-[0.7rem] text-emerald-900 dark:bg-emerald-400/15 dark:text-emerald-200">
                  {value.token}
                </code>
              </td>
              <td className="px-2.5 py-1.5 whitespace-nowrap">{entityLabel(policy, value.entity)}</td>
              <td className="px-2.5 py-1.5 text-muted-foreground">{methodLabel(value)}</td>
              <td className="px-2.5 py-1.5 text-right tabular-nums text-muted-foreground">
                {Math.round(value.score * 100)}%
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
