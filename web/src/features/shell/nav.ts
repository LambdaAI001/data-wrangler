import {
  BookOpenIcon,
  BuildingIcon,
  DatabaseIcon,
  MessagesSquareIcon,
  ShieldCheckIcon,
  TableIcon,
  type LucideIcon,
} from "lucide-react";

import type { Role } from "../../api/types";
import { atLeast } from "../../hooks";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Extra words the command palette matches on. */
  keywords: string[];
}

const CHAT: NavItem = { label: "Chat", to: "/chat", icon: MessagesSquareIcon, keywords: ["conversations", "ask"] };
const DATASETS: NavItem = { label: "Datasets", to: "/datasets", icon: TableIcon, keywords: ["files", "upload", "data"] };
const CONNECTIONS: NavItem = { label: "Connections", to: "/connections", icon: DatabaseIcon, keywords: ["database", "sql", "import"] };
const GLOSSARY: NavItem = { label: "Glossary", to: "/glossary", icon: BookOpenIcon, keywords: ["definitions", "terms", "metrics"] };
const WORKSPACE: NavItem = { label: "Workspace", to: "/settings", icon: BuildingIcon, keywords: ["members", "usage", "budget", "audit", "settings"] };
const ADMIN: NavItem = { label: "Platform admin", to: "/admin", icon: ShieldCheckIcon, keywords: ["admin", "users", "workspaces"] };

/** The pages the caller may open, in sidebar order. */
export function navItems(role: Role | null, isPlatformAdmin: boolean): NavItem[] {
  const items = [CHAT, DATASETS, GLOSSARY, CONNECTIONS];
  if (atLeast(role, "admin")) items.push(WORKSPACE);
  if (isPlatformAdmin) items.push(ADMIN);
  return items;
}

/** True when `pathname` is `to` or below it (so /datasets/x keeps Datasets active). */
export function isActivePath(pathname: string, to: string): boolean {
  return pathname === to || pathname.startsWith(`${to}/`);
}
