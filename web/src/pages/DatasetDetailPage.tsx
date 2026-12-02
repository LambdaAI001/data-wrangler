import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";

import { api } from "../api/client";
import type { DatasetDetail } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { statusClass, ui } from "../ui";
import { atLeast, useWorkspace } from "../hooks";

export function DatasetDetailPage() {
  const { datasetId } = useParams();
  const { role } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api<DatasetDetail>(`/api/v1/datasets/${datasetId}`),
    refetchInterval: (query) => (query.state.data?.status === "processing" ? 2000 : false),
  });
  const remove = useMutation({
    mutationFn: () => api(`/api/v1/datasets/${datasetId}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
      void navigate("/datasets");
    },
  });
  const refresh = useMutation({
    mutationFn: () => api(`/api/v1/datasets/${datasetId}/refresh`, { method: "POST" }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] }),
  });

  if (detail.error) return <ErrorNotice error={detail.error} />;
  if (!detail.data) return <p>Loading…</p>;
  const d = detail.data;
  const canWrite = atLeast(role, "member");

  return (
    <div className={ui.page}>
      <Link className={ui.anchor} to="/datasets">← Datasets</Link>
      <div className={ui.row}>
        <h2 className={ui.h2}>{d.name}</h2>
        <span className={statusClass(d.status)}>{d.status}</span>
        <span className="flex-1" />
        {canWrite && d.source_query && (
          <button className={ui.link} onClick={() => refresh.mutate()} disabled={d.status === "processing"}>
            Refresh from database
          </button>
        )}
        {canWrite && (
          <button
            className={ui.danger}
            onClick={() => window.confirm(`Delete ${d.name}?`) && remove.mutate()}
          >
            Delete
          </button>
        )}
      </div>
      <ErrorNotice error={remove.error ?? refresh.error} />
      {d.error_message && <div className={ui.error}>{d.error_message}</div>}
      {d.source_query && <pre className={ui.pre}>{d.source_query}</pre>}
      {d.profile && (
        <>
          <p className={ui.muted}>
            {d.profile.row_count.toLocaleString()} rows × {d.profile.column_count} columns
          </p>
          <h3 className={ui.h3}>Columns</h3>
          <table className={ui.table}>
            <thead>
              <tr>
                <th>Column</th>
                <th>Type</th>
                <th>Missing</th>
                <th>Distinct</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {d.profile.columns.map((c) => (
                <tr key={c.name}>
                  <td>{c.name}</td>
                  <td>
                    <code>{c.dtype}</code>
                  </td>
                  <td>{c.null_count.toLocaleString()}</td>
                  <td>{c.unique_count.toLocaleString()}</td>
                  <td>
                    {c.non_numeric_values?.length
                      ? `Mostly numbers stored as text; codes: ${c.non_numeric_values.join(", ")}`
                      : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3 className={ui.h3}>Sample rows</h3>
          <div className="overflow-x-auto">
            <table className={ui.table}>
              <thead>
                <tr>
                  {d.profile.columns.map((c) => (
                    <th key={c.name}>{c.name}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {d.profile.sample_rows.map((row, index) => (
                  <tr key={index}>
                    {d.profile!.columns.map((c) => (
                      <td key={c.name}>{formatCell(row[c.name])}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}
