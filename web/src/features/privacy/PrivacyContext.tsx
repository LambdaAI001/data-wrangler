/** One answer's masked values, shared by its privacy step and placeholder hovers. */
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { MaskedValue, PrivacySummary } from "@/api/types";

interface PrivacyValues {
  values: MaskedValue[];
  /** Placeholder -> value (partly hidden, or in full once revealed). */
  byToken: Map<string, string>;
  revealed: boolean;
  revealing: boolean;
  /** Fetch the full values (audited); undefined when this answer cannot be revealed. */
  reveal?: () => void;
  hide: () => void;
}

const PrivacyValuesContext = createContext<PrivacyValues | null>(null);

export function usePrivacyValues(): PrivacyValues | null {
  return useContext(PrivacyValuesContext);
}

interface ProviderProps {
  summary: PrivacySummary | null | undefined;
  conversationId: string;
  /** The saved answer's id; null while the answer is still being written. */
  messageId: string | null;
  children: ReactNode;
}

export function PrivacyProvider({ summary, conversationId, messageId, children }: ProviderProps) {
  const [full, setFull] = useState<MaskedValue[] | null>(null);
  const [revealing, setRevealing] = useState(false);
  const values = full ?? summary?.values ?? [];

  const reveal = useCallback(async () => {
    if (!messageId) return;
    setRevealing(true);
    try {
      const url = `/api/v1/privacy/conversations/${conversationId}/messages/${messageId}/reveal`;
      const result = await api<{ values: MaskedValue[] }>(url, { method: "POST" });
      setFull(result.values);
    } catch {
      toast.error("Could not reveal the values");
    } finally {
      setRevealing(false);
    }
  }, [conversationId, messageId]);
  const canReveal = Boolean(messageId) && (summary?.values?.length ?? 0) > 0;

  const context = useMemo<PrivacyValues>(
    () => ({
      values,
      byToken: new Map(values.map((v) => [v.token, v.value])),
      revealed: full !== null,
      revealing,
      reveal: canReveal ? () => void reveal() : undefined,
      hide: () => setFull(null),
    }),
    [values, full, revealing, canReveal, reveal],
  );

  return <PrivacyValuesContext.Provider value={context}>{children}</PrivacyValuesContext.Provider>;
}
