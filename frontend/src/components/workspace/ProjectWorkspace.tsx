import { useParams } from "react-router-dom";
import { ErrorBoundary } from "../../routes/ErrorBoundary";
import { NotAuthorizedState } from "../../routes/NotAuthorizedState";
import { useCapabilities } from "../../auth/useCapabilities";
import type { Permission } from "../../auth/capabilities";
import { HealthOverview } from "./HealthOverview";
import { RequirementsList } from "./RequirementsList";
import { ProcessStepsList } from "./ProcessStepsList";
import { SolutionDecisionsList } from "./SolutionDecisionsList";
import { TestingTrainingList } from "./TestingTrainingList";
import { IssuesList } from "./IssuesList";
import { UploadsPanel } from "./UploadsPanel";
import { DeliverablesPanel } from "./DeliverablesPanel";
import { TeamAccessTab } from "./TeamAccessTab";
import { SupportTab } from "./SupportTab";
import { Tabs } from "../ui/Tabs";
import { StateCard } from "../ui/StateCard";

type Tab =
  | "overview" | "requirements" | "process" | "solution" | "testing"
  | "issues" | "support" | "deliverables" | "documents" | "team-access";

const TABS: { id: Tab; label: string; capability: Permission }[] = [
  { id: "overview", label: "Overview", capability: "health:read" },
  { id: "requirements", label: "Requirements", capability: "requirements:read" },
  { id: "process", label: "Process steps", capability: "process_steps:read" },
  { id: "solution", label: "Solution decisions", capability: "solution:read" },
  { id: "testing", label: "Testing & training", capability: "testing:read" },
  { id: "issues", label: "Issues", capability: "issues:read" },
  { id: "support", label: "Support", capability: "issues:read" },
  { id: "deliverables", label: "Deliverables", capability: "documents:read" },
  { id: "documents", label: "Uploads", capability: "uploads:read" },
  { id: "team-access", label: "Team access", capability: "project:grants:manage" },
];

function isTab(value: string | undefined): value is Tab {
  return value !== undefined && TABS.some((t) => t.id === value);
}

export function ProjectWorkspace({ sessionId }: { sessionId: string }) {
  const { tab: rawTab } = useParams<{ tab?: string }>();
  const capabilities = useCapabilities();

  const visibleTabs = TABS.filter((t) => capabilities.can(t.capability));

  if (visibleTabs.length === 0) {
    return (
      <StateCard
        tone="not-authorized"
        title="No workspace sections available"
        description="Your account doesn't have access to any project workspace sections."
        primaryAction={{ label: "Back to home", to: "/" }}
      />
    );
  }

  const requestedTab: Tab | null = isTab(rawTab) ? rawTab : null;
  const requestedTabConfig = requestedTab
    ? TABS.find((t) => t.id === requestedTab)!
    : null;
  const requestedIsDenied =
    requestedTabConfig !== null &&
    !capabilities.can(requestedTabConfig.capability);

  const fallbackTab: Tab = visibleTabs[0].id;
  const activeTab: Tab = requestedTab ?? fallbackTab;

  function tabPath(id: Tab): string {
    return id === "overview" ? `/p/${sessionId}` : `/p/${sessionId}/${id}`;
  }

  const items = visibleTabs.map((t) => ({
    id: t.id,
    label: t.label,
    to: tabPath(t.id),
  }));

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Tabs
        ariaLabel="Project sections"
        activeId={requestedIsDenied ? null : activeTab}
        items={items}
      />

      <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6">
        <ErrorBoundary
          key={`${sessionId}-${activeTab}-${requestedIsDenied}`}
          fallback={(error, reset) => (
            <StateCard
              tone="error"
              title="This tab couldn't be displayed"
              description="Something went wrong while rendering this section. You can switch to another tab, or try again."
              detail={error.message || null}
              primaryAction={{ label: "Try again", onClick: reset }}
            />
          )}
        >
          <div
            className="mx-auto max-w-3xl"
            role="tabpanel"
            aria-labelledby={!requestedIsDenied ? `tab-${activeTab}` : undefined}
          >
            {requestedIsDenied ? (
              <NotAuthorizedState
                inline
                title="You don't have access to this section"
                description="Your account doesn't have the permissions required to view this project section."
              />
            ) : (
              <>
                {activeTab === "overview" && <HealthOverview sessionId={sessionId} />}
                {activeTab === "requirements" && <RequirementsList sessionId={sessionId} />}
                {activeTab === "process" && <ProcessStepsList sessionId={sessionId} />}
                {activeTab === "solution" && <SolutionDecisionsList sessionId={sessionId} />}
                {activeTab === "testing" && <TestingTrainingList sessionId={sessionId} />}
                {activeTab === "issues" && <IssuesList sessionId={sessionId} />}
                {activeTab === "support" && <SupportTab sessionId={sessionId} />}
                {activeTab === "deliverables" && <DeliverablesPanel sessionId={sessionId} />}
                {activeTab === "documents" && <UploadsPanel sessionId={sessionId} />}
                {activeTab === "team-access" && <TeamAccessTab sessionId={sessionId} />}
              </>
            )}
          </div>
        </ErrorBoundary>
      </div>
    </div>
  );
}