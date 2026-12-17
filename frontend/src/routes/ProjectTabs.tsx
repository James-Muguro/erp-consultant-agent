import { LayoutGrid, MessageSquare } from "lucide-react";
import { useMatch } from "react-router-dom";
import { Tabs } from "../components/ui/Tabs";

export function ProjectTabs({ sessionId }: { sessionId: string }) {
  const isChatTab = Boolean(useMatch("/p/:sessionId/chat"));

  return (
    <Tabs
      ariaLabel="Workspace view"
      variant="topbar"
      activeId={isChatTab ? "chat" : "workspace"}
      items={[
        {
          id: "workspace",
          label: "Workspace",
          to: `/p/${sessionId}`,
          icon: <LayoutGrid size={14} aria-hidden="true" />,
        },
        {
          id: "chat",
          label: "Chat",
          to: `/p/${sessionId}/chat`,
          icon: <MessageSquare size={14} aria-hidden="true" />,
        },
      ]}
    />
  );
}