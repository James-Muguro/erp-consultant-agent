import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { InboxItem } from "../types";
import { InboxDetailPage } from "./InboxDetailPage";

vi.mock("../api/client", () => ({
  api: {
    getInboxItem: vi.fn(),
    markInboxItemUnread: vi.fn(),
    markInboxItemRead: vi.fn(),
    resolveInboxItem: vi.fn(),
  },
}));

import { api } from "../api/client";

const apiMock = api as unknown as {
  getInboxItem: ReturnType<typeof vi.fn>;
  markInboxItemUnread: ReturnType<typeof vi.fn>;
  markInboxItemRead: ReturnType<typeof vi.fn>;
  resolveInboxItem: ReturnType<typeof vi.fn>;
};

const item: InboxItem = {
  id: "inbox-1",
  source_type: "erp_user_request",
  source_id: "request-1",
  session_id: "project-1",
  organization_id: null,
  status: "pending",
  created_at: "2026-01-01T00:00:00Z",
  resolved_at: null,
  title: "Review requirements",
  subtitle: "New ERP User request",
  context_url: "/p/project-1",
  read_at: "2026-01-01T00:01:00Z",
};

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={["/inbox/inbox-1"]}>
      <Routes>
        <Route path="/inbox/:itemId" element={<InboxDetailPage />} />
        <Route path="/inbox" element={<p>Inbox list</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  apiMock.getInboxItem.mockReset().mockResolvedValue(item);
  apiMock.markInboxItemUnread.mockReset().mockResolvedValue({ read: false });
  apiMock.markInboxItemRead.mockReset().mockResolvedValue({ read: true });
  apiMock.resolveInboxItem.mockReset().mockResolvedValue({ resolved: true });
});

describe("InboxDetailPage", () => {
  it("loads the recipient's detail and supports unread and workflow actions", async () => {
    renderDetail();
    expect(await screen.findByRole("heading", { name: "Review requirements" })).toBeInTheDocument();
    expect(apiMock.getInboxItem).toHaveBeenCalledWith("inbox-1");

    await userEvent.click(screen.getByRole("button", { name: "Mark unread" }));
    expect(apiMock.markInboxItemUnread).toHaveBeenCalledWith("inbox-1");
    expect(screen.getByRole("button", { name: "Mark read" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open workflow" })).toHaveAttribute(
      "href",
      "/p/project-1",
    );
  });

  it("resolves a pending item and returns to the inbox", async () => {
    renderDetail();
    await screen.findByRole("heading", { name: "Review requirements" });
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    expect(apiMock.resolveInboxItem).toHaveBeenCalledWith("inbox-1");
    expect(await screen.findByText("Inbox list")).toBeInTheDocument();
  });
});
