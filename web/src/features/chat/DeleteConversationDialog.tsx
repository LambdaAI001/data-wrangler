import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { toast } from "sonner";

import { api } from "@/api/client";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";

import { conversationTitle } from "./conversation-groups";

export interface DeleteConversationDialogProps {
  conversation: { id: string; title: string | null } | null;
  /** The conversation is the one on screen: go back to a new chat after deleting. */
  isActive: boolean;
  onClose: () => void;
}

export function DeleteConversationDialog({ conversation, isActive, onClose }: DeleteConversationDialogProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/conversations/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      queryClient.removeQueries({ queryKey: ["conversation", id] });
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      toast.success("Conversation deleted");
      if (isActive) void navigate("/chat");
      onClose();
    },
    onError: (error) => {
      toast.error("Could not delete the conversation", {
        description: error instanceof Error ? error.message : undefined,
      });
    },
  });

  return (
    <AlertDialog open={conversation !== null} onOpenChange={(open) => !open && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete this conversation?</AlertDialogTitle>
          <AlertDialogDescription>
            “{conversation ? conversationTitle(conversation) : ""}” and its charts will be deleted
            for good. This cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            disabled={remove.isPending}
            onClick={(event) => {
              event.preventDefault(); // keep the dialog open until the delete finishes
              if (conversation) remove.mutate(conversation.id);
            }}
          >
            {remove.isPending ? "Deleting…" : "Delete"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
