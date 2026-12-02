import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { toast } from "sonner";

import { api } from "../../api/client";
import type { Connection, ConnectionKind } from "../../api/types";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Spinner } from "@/components/ui/spinner";
import { KIND_ORDER, KindLogo, kindMeta } from "./kinds";

export interface ConnectionForm {
  name: string;
  kind: ConnectionKind;
  host: string;
  port: string;
  database: string;
  username: string;
  password: string;
}

export const EMPTY_FORM: ConnectionForm = {
  name: "",
  kind: "postgres",
  host: "",
  port: "",
  database: "",
  username: "",
  password: "",
};

export type FormErrors = Partial<Record<keyof ConnectionForm, string>>;

/** Client-side checks matching the API's rules. On edit, a blank password keeps the stored one. */
export function validateConnection(form: ConnectionForm, editing: boolean): FormErrors {
  const errors: FormErrors = {};
  if (!form.name.trim()) errors.name = "Give the connection a name.";
  else if (form.name.trim().length > 100) errors.name = "Use 100 characters or fewer.";
  if (!form.host.trim()) errors.host = "Enter the database host.";
  else if (/\s/.test(form.host.trim())) errors.host = "A host name can't contain spaces.";
  if (form.port.trim() !== "") {
    const port = Number(form.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535) errors.port = "Use a port from 1 to 65535.";
  }
  if (!form.database.trim()) errors.database = "Enter the database name.";
  if (!form.username.trim()) errors.username = "Enter the user name.";
  if (!editing && !form.password) errors.password = "Enter the password.";
  return errors;
}

/** The request body: create sends everything; edit sends only changed fields. */
export function connectionPayload(
  form: ConnectionForm,
  original: Connection | null,
): Record<string, unknown> {
  const port = form.port.trim() === "" ? null : Number(form.port);
  const fields = {
    name: form.name.trim(),
    host: form.host.trim(),
    database: form.database.trim(),
    username: form.username.trim(),
  };
  if (!original) return { ...fields, kind: form.kind, port, password: form.password };
  const changes: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(fields)) {
    if (original[key as keyof typeof fields] !== value) changes[key] = value;
  }
  if (port !== null && port !== original.port) changes.port = port;
  if (form.password) changes.password = form.password;
  return changes;
}

function formFor(connection: Connection | null): ConnectionForm {
  if (!connection) return EMPTY_FORM;
  return {
    name: connection.name,
    kind: connection.kind,
    host: connection.host,
    port: String(connection.port),
    database: connection.database,
    username: connection.username,
    password: "",
  };
}

interface ConnectionDialogProps {
  trigger: ReactNode;
  /** Null to create a new connection. */
  connection: Connection | null;
}

export function ConnectionDialog({ trigger, connection }: ConnectionDialogProps) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        {open && <ConnectionFormBody connection={connection} onDone={() => setOpen(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function ConnectionFormBody({ connection, onDone }: { connection: Connection | null; onDone: () => void }) {
  const queryClient = useQueryClient();
  const editing = connection !== null;
  const [form, setForm] = useState<ConnectionForm>(() => formFor(connection));
  const [submitted, setSubmitted] = useState(false);
  const errors = validateConnection(form, editing);
  const save = useMutation({
    mutationFn: () =>
      editing
        ? api<Connection>(`/api/v1/connections/${connection.id}`, {
            method: "PATCH",
            body: JSON.stringify(connectionPayload(form, connection)),
          })
        : api<Connection>("/api/v1/connections", {
            method: "POST",
            body: JSON.stringify(connectionPayload(form, null)),
          }),
    onSuccess: (saved) => {
      toast.success(editing ? `Saved ${saved.name}` : `Added ${saved.name}`, {
        description: editing ? undefined : "Use Test to check Bella can reach it.",
      });
      void queryClient.invalidateQueries({ queryKey: ["connections"] });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(errors).length === 0) save.mutate();
  }

  const set = (key: keyof ConnectionForm) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const shown = (key: keyof ConnectionForm) => (submitted ? errors[key] : undefined);
  const meta = kindMeta(form.kind);

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{editing ? `Edit ${connection.name}` : "Add a database connection"}</DialogTitle>
        <DialogDescription>
          Use an account with read-only rights. Bella stores the password encrypted and never shows
          it again.
        </DialogDescription>
      </DialogHeader>

      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="conn-name" label="Name" error={shown("name")} className="sm:col-span-2">
          <Input id="conn-name" value={form.name} onChange={(e) => set("name")(e.target.value)} placeholder="Claims warehouse" aria-invalid={!!shown("name")} aria-describedby={shown("name") ? "conn-name-error" : undefined} autoFocus />
        </Field>
        <Field id="conn-kind" label="Database" className="sm:col-span-2" hint={editing ? "The database type can't change after creation." : undefined}>
          <Select value={form.kind} onValueChange={(v) => set("kind")(v)} disabled={editing}>
            <SelectTrigger id="conn-kind" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent position="popper">
              {KIND_ORDER.map((k) => (
                <SelectItem key={k} value={k}>
                  <KindLogo kind={k} className="size-5 rounded-md text-[0.55rem] shadow-none" />
                  {kindMeta(k).label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field id="conn-host" label="Host" error={shown("host")}>
          <Input id="conn-host" value={form.host} onChange={(e) => set("host")(e.target.value)} placeholder="db.internal.britam.com" autoComplete="off" spellCheck={false} aria-invalid={!!shown("host")} aria-describedby={shown("host") ? "conn-host-error" : undefined} />
        </Field>
        <Field id="conn-port" label="Port" error={shown("port")}>
          <Input id="conn-port" inputMode="numeric" value={form.port} onChange={(e) => set("port")(e.target.value)} placeholder={`${meta.defaultPort} (default)`} aria-invalid={!!shown("port")} aria-describedby={shown("port") ? "conn-port-error" : undefined} />
        </Field>
        <Field id="conn-database" label="Database name" error={shown("database")}>
          <Input id="conn-database" value={form.database} onChange={(e) => set("database")(e.target.value)} autoComplete="off" spellCheck={false} aria-invalid={!!shown("database")} aria-describedby={shown("database") ? "conn-database-error" : undefined} />
        </Field>
        <Field id="conn-username" label="User name" error={shown("username")}>
          <Input id="conn-username" value={form.username} onChange={(e) => set("username")(e.target.value)} autoComplete="off" spellCheck={false} aria-invalid={!!shown("username")} aria-describedby={shown("username") ? "conn-username-error" : undefined} />
        </Field>
        <Field id="conn-password" label="Password" error={shown("password")} className="sm:col-span-2" hint={editing ? "Leave blank to keep the saved password." : undefined}>
          <Input id="conn-password" type="password" autoComplete="new-password" value={form.password} onChange={(e) => set("password")(e.target.value)} aria-invalid={!!shown("password")} aria-describedby={shown("password") ? "conn-password-error" : undefined} />
        </Field>
      </div>

      <ErrorNotice error={save.error} />
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending && <Spinner />}
          {editing ? "Save changes" : "Add connection"}
        </Button>
      </DialogFooter>
    </form>
  );
}

interface FieldProps {
  id: string;
  label: string;
  error?: string;
  hint?: string;
  className?: string;
  children: ReactNode;
}

function Field({ id, label, error, hint, className, children }: FieldProps) {
  return (
    <div className={`grid content-start gap-1.5 ${className ?? ""}`}>
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-destructive">
          {error}
        </p>
      ) : (
        hint && <p className="text-xs text-muted-foreground">{hint}</p>
      )}
    </div>
  );
}
