import type { Role } from "../../api/types";
import { cn } from "@/lib/utils";

const ROLE_STYLE: Record<Role, string> = {
  owner: "bg-brand/12 text-brand ring-brand/25",
  admin: "bg-chart-2/12 text-foreground ring-chart-2/30",
  member: "bg-muted text-muted-foreground ring-border",
  viewer: "bg-transparent text-muted-foreground ring-border",
};

export function RoleBadge({ role, className }: { role: Role; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-5 shrink-0 items-center rounded-full px-2 text-[0.7rem] font-medium capitalize ring-1 ring-inset",
        ROLE_STYLE[role],
        className,
      )}
    >
      {role}
    </span>
  );
}
