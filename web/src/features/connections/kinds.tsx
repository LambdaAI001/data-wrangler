import { DatabaseIcon, type LucideIcon } from "lucide-react";

import type { ConnectionKind } from "../../api/types";
import { cn } from "@/lib/utils";

export interface KindMeta {
  label: string;
  defaultPort: number;
  /** Two-letter monogram for the logo tile. */
  monogram: string;
  /** Tailwind classes for the logo tile (the vendors' own colours). */
  tone: string;
  icon: LucideIcon;
}

export const KINDS: Record<ConnectionKind, KindMeta> = {
  postgres: {
    label: "PostgreSQL",
    defaultPort: 5432,
    monogram: "Pg",
    tone: "bg-[#336791] text-white",
    icon: DatabaseIcon,
  },
  mysql: {
    label: "MySQL",
    defaultPort: 3306,
    monogram: "My",
    tone: "bg-[#00758F] text-white",
    icon: DatabaseIcon,
  },
  sqlserver: {
    label: "SQL Server",
    defaultPort: 1433,
    monogram: "MS",
    tone: "bg-[#A91D22] text-white",
    icon: DatabaseIcon,
  },
};

export const KIND_ORDER: ConnectionKind[] = ["postgres", "mysql", "sqlserver"];

export function kindMeta(kind: ConnectionKind): KindMeta {
  return KINDS[kind] ?? { ...KINDS.postgres, label: kind, monogram: kind.slice(0, 2), tone: "bg-muted text-foreground" };
}

/** Square logo tile for a database kind. */
export function KindLogo({ kind, className }: { kind: ConnectionKind; className?: string }) {
  const meta = kindMeta(kind);
  return (
    <span
      className={cn(
        "flex size-10 shrink-0 items-center justify-center rounded-xl font-mono text-sm font-semibold shadow-sm",
        meta.tone,
        className,
      )}
      aria-hidden="true"
    >
      {meta.monogram}
    </span>
  );
}
