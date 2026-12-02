import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";

import { Button } from "@/components/ui/button";

/** "21–40 of 75" for limit/offset paging (an en dash between the bounds). */
export function pageRange(offset: number, count: number, total: number): string {
  if (total === 0 || count === 0) return `0 of ${total.toLocaleString()}`;
  return `${(offset + 1).toLocaleString()}–${(offset + count).toLocaleString()} of ${total.toLocaleString()}`;
}

interface PagerProps {
  offset: number;
  limit: number;
  /** Items on the current page. */
  count: number;
  total: number;
  onChange: (offset: number) => void;
  label: string;
}

/** Previous/next controls for the API's limit/offset paging. Hidden when it all fits. */
export function Pager({ offset, limit, count, total, onChange, label }: PagerProps) {
  if (total <= limit && offset === 0) return null;
  return (
    <nav
      aria-label={`${label} pages`}
      className="mt-3 flex items-center justify-between gap-2 text-sm text-muted-foreground"
    >
      <span aria-live="polite">{pageRange(offset, count, total)}</span>
      <div className="flex gap-1">
        <Button
          variant="outline"
          size="sm"
          disabled={offset === 0}
          onClick={() => onChange(Math.max(0, offset - limit))}
        >
          <ChevronLeftIcon data-icon="inline-start" />
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={offset + limit >= total}
          onClick={() => onChange(offset + limit)}
        >
          Next
          <ChevronRightIcon data-icon="inline-end" />
        </Button>
      </div>
    </nav>
  );
}
