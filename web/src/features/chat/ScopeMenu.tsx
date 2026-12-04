import { DatabaseIcon, ExternalLinkIcon, SquarePenIcon } from "lucide-react";
import { Link } from "react-router";

import type { Dataset } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export interface ScopeMenuProps {
  datasetIds: string[];
  datasets: Dataset[] | undefined;
}

/**
 * Which datasets this conversation may use. A conversation keeps its scope (its answers were
 * worked out on those datasets), so changing it starts a new chat with the current ones
 * already picked.
 */
export function ScopeMenu({ datasetIds, datasets }: ScopeMenuProps) {
  const all = datasetIds.length === 0;
  const label = all ? "All datasets" : `${datasetIds.length} dataset${datasetIds.length === 1 ? "" : "s"}`;
  const listed = datasetIds.map((id) => ({ id, dataset: datasets?.find((d) => d.id === id) }));
  // Removed datasets are left out: a new chat can't be scoped to them.
  const kept = listed.flatMap(({ id, dataset }) => (dataset ? [id] : []));
  const change = kept.length === 0 ? "/chat" : `/chat?datasets=${kept.join(",")}`;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 gap-1.5 rounded-full px-2.5 text-xs font-normal text-muted-foreground"
          aria-label={`Datasets in this chat: ${label}`}
        >
          <DatabaseIcon aria-hidden="true" />
          {label}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
          {all ? "Bella can use every ready dataset in this workspace." : "This chat is limited to:"}
        </DropdownMenuLabel>
        {listed.map(({ id, dataset }) =>
          dataset ? (
            <DropdownMenuItem key={id} asChild>
              <Link to={`/datasets/${id}`}>
                <DatabaseIcon aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{dataset.name}</span>
                <ExternalLinkIcon aria-hidden="true" className="text-muted-foreground" />
              </Link>
            </DropdownMenuItem>
          ) : (
            <DropdownMenuItem key={id} disabled>
              <DatabaseIcon aria-hidden="true" /> A removed dataset
            </DropdownMenuItem>
          ),
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to={change}>
            <SquarePenIcon aria-hidden="true" /> New chat with different datasets
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
