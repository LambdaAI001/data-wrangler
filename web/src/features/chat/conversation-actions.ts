import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api } from "@/api/client";

export interface ConversationChange {
  id: string;
  title?: string;
  pinned?: boolean;
}

/** Rename or (un)pin a conversation; the history and the open conversation refresh. */
export function useUpdateConversation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...change }: ConversationChange) =>
      api(`/api/v1/conversations/${id}`, { method: "PATCH", body: JSON.stringify(change) }),
    onSuccess: (_, { id, pinned }) => {
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      void queryClient.invalidateQueries({ queryKey: ["conversation", id] });
      if (pinned !== undefined) toast.success(pinned ? "Pinned to the top" : "Unpinned");
    },
    onError: (error) => {
      toast.error("Could not update the conversation", {
        description: error instanceof Error ? error.message : undefined,
      });
    },
  });
}
