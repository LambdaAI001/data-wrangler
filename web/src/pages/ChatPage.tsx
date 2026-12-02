import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api, apiFetch, downloadFile } from "../api/client";
import { readEvents, type StreamEvent } from "../api/sse";
import type { ConversationDetail, ConversationSummary, Dataset, Message, Page } from "../api/types";
import { ArtifactImage } from "../components/ArtifactImage";
import { ErrorNotice } from "../components/ErrorNotice";
import { ui } from "../ui";
import { Markdown } from "../components/Markdown";
import { ToolCallView } from "../components/ToolCallView";
import { useWorkspace } from "../hooks";

interface LiveStep {
  callId: string;
  tool: string;
  args: Record<string, unknown>;
  output?: string;
  isError?: boolean;
  done: boolean;
}

interface LiveTurn {
  question: string;
  steps: LiveStep[];
  artifacts: string[];
  error: string | null;
}

/** Apply one stream event to the in-progress turn. Exported for tests. */
export function applyEvent(turn: LiveTurn, { event, data }: StreamEvent): LiveTurn {
  switch (event) {
    case "tool_call":
      return {
        ...turn,
        steps: [
          ...turn.steps,
          {
            callId: String(data.call_id),
            tool: String(data.tool),
            args: (data.arguments as Record<string, unknown>) ?? {},
            done: false,
          },
        ],
      };
    case "tool_result":
      return {
        ...turn,
        steps: turn.steps.map((s) =>
          s.callId === data.call_id
            ? { ...s, output: String(data.output ?? ""), isError: Boolean(data.is_error), done: true }
            : s,
        ),
      };
    case "artifact":
      return { ...turn, artifacts: [...turn.artifacts, String(data.artifact_id)] };
    case "error":
      return { ...turn, error: String(data.message ?? "Something went wrong.") };
    default:
      return turn;
  }
}

export function ChatPage() {
  const { conversationId } = useParams();
  const { workspace } = useWorkspace();
  const conversations = useQuery({
    queryKey: ["conversations", workspace?.id],
    queryFn: () => api<Page<ConversationSummary>>("/api/v1/conversations?limit=100"),
  });

  return (
    <div className="flex h-[calc(100vh-53px)] min-h-0 flex-1">
      <aside className="w-72 shrink-0 overflow-y-auto border-r border-stone-200 bg-white p-3 dark:border-stone-800 dark:bg-stone-900">
        <NewConversation />
        <ErrorNotice error={conversations.error} />
        <ul className="mt-3">
          {conversations.data?.items.map((c) => (
            <li key={c.id}>
              <Link
                to={`/chat/${c.id}`}
                className={`block truncate rounded-lg px-2 py-1.5 ${c.id === conversationId ? "bg-sky-50 text-sky-800 dark:bg-sky-950 dark:text-sky-300" : "hover:bg-stone-100 dark:hover:bg-stone-800"}`}
              >{c.title ?? "Untitled conversation"}</Link>
            </li>
          ))}
        </ul>
        {conversations.data?.items.length === 0 && (
          <p className={ui.muted}>No conversations yet.</p>
        )}
      </aside>
      <section className="flex min-w-0 flex-1 flex-col">
        {conversationId ? (
          <Conversation key={conversationId} id={conversationId} />
        ) : (
          <div className="m-auto max-w-md space-y-2 text-center">
            <h2 className={ui.h2}>Ask a question about your data</h2>
            <p className={ui.muted}>
              Start a new conversation. Bella answers by running code on your datasets and
              shows you the code behind every number.
            </p>
          </div>
        )}
      </section>
    </div>
  );
}

function NewConversation() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { workspace } = useWorkspace();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const datasets = useQuery({
    queryKey: ["datasets", workspace?.id],
    queryFn: () => api<Page<Dataset>>("/api/v1/datasets?limit=200"),
    enabled: open,
  });
  const create = useMutation({
    mutationFn: () =>
      api<{ id: string }>("/api/v1/conversations", {
        method: "POST",
        body: JSON.stringify({ dataset_ids: selected }),
      }),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      setOpen(false);
      setSelected([]);
      void navigate(`/chat/${created.id}`);
    },
  });

  if (!open) return <button className={ui.button} onClick={() => setOpen(true)}>New conversation</button>;
  const ready = datasets.data?.items.filter((d) => d.status === "ready") ?? [];
  return (
    <div className={ui.panel}>
      <p className={ui.muted}>Limit to datasets (optional; none selected means all):</p>
      {ready.map((d) => (
        <label key={d.id} className="my-1 flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={selected.includes(d.id)}
            onChange={(e) =>
              setSelected(e.target.checked ? [...selected, d.id] : selected.filter((x) => x !== d.id))
            }
          />
          {d.name}
        </label>
      ))}
      <div className={ui.row}>
        <button className={ui.button} onClick={() => create.mutate()} disabled={create.isPending}>
          Start
        </button>
        <button className={ui.link} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      <ErrorNotice error={create.error} />
    </div>
  );
}

function Conversation({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const detail = useQuery({
    queryKey: ["conversation", id],
    queryFn: () => api<ConversationDetail>(`/api/v1/conversations/${id}`),
  });
  const [draft, setDraft] = useState("");
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [sendError, setSendError] = useState<unknown>(null);

  const remove = useMutation({
    mutationFn: () => api(`/api/v1/conversations/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      void navigate("/chat");
    },
  });

  async function send(e: FormEvent) {
    e.preventDefault();
    const question = draft.trim();
    if (!question || live) return;
    setDraft("");
    setSendError(null);
    setLive({ question, steps: [], artifacts: [], error: null });
    try {
      const response = await apiFetch(`/api/v1/conversations/${id}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: question }),
      });
      await readEvents(response, (event) => setLive((turn) => (turn ? applyEvent(turn, event) : turn)));
    } catch (error) {
      setSendError(error);
    } finally {
      await queryClient.invalidateQueries({ queryKey: ["conversation", id] });
      void queryClient.invalidateQueries({ queryKey: ["conversations"] });
      setLive(null);
    }
  }

  if (detail.error) return <ErrorNotice error={detail.error} />;
  if (!detail.data) return <p>Loading…</p>;
  const conversation = detail.data;

  return (
    <>
      <div className="flex items-center gap-2 border-b border-stone-200 px-5 py-2.5 dark:border-stone-800">
        <h2 className={ui.h2}>{conversation.title ?? "New conversation"}</h2>
        <span className="flex-1" />
        <button
          className={ui.link}
          onClick={() => void downloadFile(`/api/v1/conversations/${id}/export`, "report.html")}
        >
          Export HTML
        </button>
        <button
          className={ui.link}
          onClick={() =>
            void downloadFile(`/api/v1/conversations/${id}/export?format=docx`, "report.docx")
          }
        >
          Export Word
        </button>
        <button
          className={ui.danger}
          onClick={() => window.confirm("Delete this conversation?") && remove.mutate()}
        >
          Delete
        </button>
      </div>
      <ErrorNotice error={remove.error} />
      <div className="flex-1 overflow-y-auto px-5 py-4">
        {conversation.messages.map((m) => (
          <MessageView key={m.id} message={m} />
        ))}
        {live && <LiveTurnView turn={live} />}
      </div>
      <ErrorNotice error={sendError} />
      <form className="flex gap-2 border-t border-stone-200 bg-white px-5 py-3 dark:border-stone-800 dark:bg-stone-900" onSubmit={(e) => void send(e)}>
        <textarea className={`${ui.input} w-full`}
          value={draft}
          placeholder="Ask about your data…"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
          disabled={!!live}
        />
        <button className={ui.button} type="submit" disabled={!!live || !draft.trim()}>
          {live ? "Working…" : "Ask"}
        </button>
      </form>
    </>
  );
}

export function MessageView({ message }: { message: Message }) {
  if (message.role === "user") return <div className="mx-auto mb-4 max-w-4xl rounded-lg px-3.5 py-2.5 whitespace-pre-wrap bg-sky-50 dark:bg-sky-950">{message.content}</div>;
  const verified = (message.tool_calls ?? []).some((c) => c.tool === "run_python" && !c.is_error);
  return (
    <div className="mx-auto mb-4 max-w-4xl rounded-lg px-3.5 py-2.5 border bg-white dark:bg-stone-900 border-stone-200 dark:border-stone-800">
      {(message.tool_calls ?? []).map((call) => (
        <ToolCallView
          key={call.call_id}
          tool={call.tool}
          args={call.arguments}
          output={call.output}
          isError={call.is_error}
        />
      ))}
      {message.error_message ? (
        <div className={ui.error}>{message.error_message}</div>
      ) : (
        <Markdown>{message.content}</Markdown>
      )}
      {message.artifact_ids.map((a) => (
        <ArtifactImage key={a} artifactId={a} />
      ))}
      {!message.error_message && (
        <p className={`mt-2 flex flex-wrap items-center gap-2 text-xs ${ui.muted}`}>
          <span className={`rounded-full border px-2 py-0.5 ${verified ? "border-green-700 text-green-700 dark:border-green-400 dark:text-green-400" : "border-amber-700 text-amber-700 dark:border-amber-400 dark:text-amber-400"}`}>
            {verified ? "verified by code" : "not verified"}
          </span>
          {message.model}
          {message.prompt_tokens !== null &&
            ` · ${(message.prompt_tokens ?? 0) + (message.completion_tokens ?? 0)} tokens`}
          {message.cost_usd !== null && ` · $${Number(message.cost_usd).toFixed(4)}`}
          {message.latency_ms !== null && ` · ${(message.latency_ms / 1000).toFixed(1)}s`}
        </p>
      )}
    </div>
  );
}

function LiveTurnView({ turn }: { turn: LiveTurn }) {
  return (
    <>
      <div className="mx-auto mb-4 max-w-4xl rounded-lg px-3.5 py-2.5 whitespace-pre-wrap bg-sky-50 dark:bg-sky-950">{turn.question}</div>
      <div className="mx-auto mb-4 max-w-4xl rounded-lg px-3.5 py-2.5 border bg-white dark:bg-stone-900 border-dashed border-stone-300 dark:border-stone-700">
        {turn.steps.map((s) => (
          <ToolCallView
            key={s.callId}
            tool={s.tool}
            args={s.args}
            output={s.output}
            isError={s.isError}
            running={!s.done}
          />
        ))}
        {turn.artifacts.map((a) => (
          <ArtifactImage key={a} artifactId={a} />
        ))}
        {turn.error ? (
          <div className={ui.error}>{turn.error}</div>
        ) : (
          <p className={`italic ${ui.muted}`}>Analysing…</p>
        )}
      </div>
    </>
  );
}
