import { useState } from "react";

import { atLeast, useWorkspace } from "../hooks";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Audit } from "@/features/settings/Audit";
import { Members } from "@/features/settings/Members";
import { Privacy } from "@/features/settings/Privacy";
import { Usage } from "@/features/settings/Usage";
import { RoleBadge } from "@/features/shell/RoleBadge";
import { Forbidden, Page, PageHeader } from "@/features/shell/page";

type Tab = "members" | "usage" | "privacy" | "audit";

/** Workspace administration (admins and owners). */
export function SettingsPage() {
  const { workspace, role } = useWorkspace();
  const [tab, setTab] = useState<Tab>("members");
  if (!workspace || !role) return null;
  if (!atLeast(role, "admin")) {
    return <Forbidden>Only workspace admins and owners can manage this workspace.</Forbidden>;
  }

  return (
    <Page>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {workspace.name}
            <RoleBadge role={role} />
          </span>
        }
        description="Members, usage and the activity log for this workspace."
      />
      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)}>
        <TabsList className="mb-4">
          <TabsTrigger value="members">Members</TabsTrigger>
          <TabsTrigger value="usage">Usage &amp; budget</TabsTrigger>
          <TabsTrigger value="privacy">Privacy</TabsTrigger>
          <TabsTrigger value="audit">Audit log</TabsTrigger>
        </TabsList>
        <TabsContent value="members">
          <Members workspaceId={workspace.id} />
        </TabsContent>
        <TabsContent value="usage">
          <Usage workspaceId={workspace.id} workspaceName={workspace.name} isOwner={role === "owner"} />
        </TabsContent>
        <TabsContent value="privacy">
          <Privacy workspace={workspace} isOwner={role === "owner"} />
        </TabsContent>
        <TabsContent value="audit">
          <Audit workspaceId={workspace.id} />
        </TabsContent>
      </Tabs>
    </Page>
  );
}
