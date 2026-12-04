import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiError } from "../../api/client";
import { ErrorNotice } from "../../components/ErrorNotice";
import { sectionRoot } from "../../hooks";
import { initials } from "./AppSidebar";
import { isPaletteShortcut } from "./CommandPalette";
import { ConfirmDialog } from "./ConfirmDialog";
import { isActivePath, navItems } from "./nav";
import { pageRange } from "./Pager";
import { SignInScreen, TAGLINE } from "./SignInScreen";

describe("navigation", () => {
  it("shows admin pages only to the right roles", () => {
    const labels = (role: Parameters<typeof navItems>[0], admin: boolean) =>
      navItems(role, admin).map((i) => i.label);
    expect(labels("member", false)).toEqual(["Chat", "Datasets", "Glossary", "Connections"]);
    expect(labels("admin", false)).toEqual(["Chat", "Datasets", "Glossary", "Connections", "Workspace"]);
    expect(labels("viewer", true)).toEqual(["Chat", "Datasets", "Glossary", "Connections", "Platform admin"]);
    expect(labels(null, false)).toEqual(["Chat", "Datasets", "Glossary", "Connections"]);
  });

  it("keeps a section active on its detail pages only", () => {
    expect(isActivePath("/datasets", "/datasets")).toBe(true);
    expect(isActivePath("/datasets/abc", "/datasets")).toBe(true);
    expect(isActivePath("/datasets-old", "/datasets")).toBe(false);
    expect(isActivePath("/chat", "/datasets")).toBe(false);
  });

  it("leaves per-record pages when switching workspace", () => {
    expect(sectionRoot("/chat/123")).toBe("/chat");
    expect(sectionRoot("/datasets/abc")).toBe("/datasets");
    expect(sectionRoot("/datasets")).toBeNull();
    expect(sectionRoot("/settings")).toBeNull();
  });
});

describe("helpers", () => {
  const key = (k: string, mods: Partial<KeyboardEvent> = {}) => ({
    key: k,
    metaKey: false,
    ctrlKey: false,
    altKey: false,
    shiftKey: false,
    ...mods,
  });

  it("recognises Ctrl+K and Cmd+K only", () => {
    expect(isPaletteShortcut(key("k", { ctrlKey: true }))).toBe(true);
    expect(isPaletteShortcut(key("K", { metaKey: true }))).toBe(true);
    expect(isPaletteShortcut(key("k"))).toBe(false);
    expect(isPaletteShortcut(key("k", { ctrlKey: true, shiftKey: true }))).toBe(false);
    expect(isPaletteShortcut(key("j", { ctrlKey: true }))).toBe(false);
  });

  it("makes avatar initials", () => {
    expect(initials("Jane Wanjiru Doe", null)).toBe("JD");
    expect(initials(null, "john.smith@britam.com")).toBe("JS");
    expect(initials("bella", null)).toBe("BE");
    expect(initials(null, null)).toBe("?");
  });

  it("describes page ranges", () => {
    expect(pageRange(0, 25, 60)).toBe("1–25 of 60");
    expect(pageRange(50, 10, 60)).toBe("51–60 of 60");
    expect(pageRange(0, 0, 0)).toBe("0 of 0");
  });
});

describe("ErrorNotice", () => {
  it("renders nothing without an error", () => {
    const { container } = render(<ErrorNotice error={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the message and a copyable request id", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    render(<ErrorNotice error={new ApiError(500, "error", "Database unavailable", {}, "req-42")} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Database unavailable");
    expect(screen.getByText("req-42")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Copy request ID" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("req-42"));
    expect(await screen.findByRole("button", { name: "Request ID copied" })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("falls back to a generic message for non-errors", () => {
    render(<ErrorNotice error="boom" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong.");
  });
});

describe("SignInScreen", () => {
  it("shows the tagline, the human mascot and one sign-in button", () => {
    const onSignIn = vi.fn<() => Promise<void>>().mockResolvedValue(undefined);
    render(<SignInScreen onSignIn={onSignIn} />);
    expect(screen.getByText(TAGLINE)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Bella, Britam's AI assistant/ })).toBeInTheDocument();
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]!);
    expect(onSignIn).toHaveBeenCalledOnce();
  });
});

describe("ConfirmDialog", () => {
  function setup(onConfirm: () => Promise<unknown>) {
    render(
      <ConfirmDialog
        trigger={<button>Delete it</button>}
        title="Delete thing?"
        description="This cannot be undone."
        confirmLabel="Delete"
        onConfirm={onConfirm}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
  }

  it("runs the action and closes", async () => {
    const onConfirm = vi.fn<() => Promise<unknown>>().mockResolvedValue(undefined);
    setup(onConfirm);
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("This cannot be undone.");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("stays open and shows the error when the action fails", async () => {
    setup(() => Promise.reject(new Error("Not allowed")));
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Not allowed")).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("does nothing on cancel", async () => {
    const onConfirm = vi.fn<() => Promise<unknown>>().mockResolvedValue(undefined);
    setup(onConfirm);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
