import { useCallback, useEffect, useState } from "react";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { GovernancePanel } from "./components/GovernancePanel";
import { LoginPage } from "./components/LoginPage";
import { TopNav } from "./components/TopNav";
import { api, getStoredToken, setStoredToken } from "./lib/api";
import type { HealthInfo, SpaceSummary, UserProfile } from "./types";

export function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [spaces, setSpaces] = useState<SpaceSummary[]>([]);
  const [activeTab, setActiveTab] = useState<"chat" | "governance">("chat");
  const [booting, setBooting] = useState(true);

  const loadWorkspaceMeta = useCallback(async () => {
    const [spList, healthInfo] = await Promise.all([
      api.listSpaces(),
      api.health().catch(() => null),
    ]);
    setSpaces(spList);
    if (healthInfo) setHealth(healthInfo);
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      try {
        const healthInfo = await api.health().catch(() => null);
        if (!cancelled && healthInfo) setHealth(healthInfo);
        if (getStoredToken()) {
          const me = await api.me();
          if (!cancelled) {
            setUser(me);
            const spList = await api.listSpaces();
            if (!cancelled) setSpaces(spList);
          }
        }
      } catch {
        setStoredToken(null);
        if (!cancelled) setUser(null);
      } finally {
        if (!cancelled) setBooting(false);
      }
    }
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleLoggedIn(loggedUser: UserProfile) {
    setUser(loggedUser);
    setActiveTab("chat");
    await loadWorkspaceMeta();
  }

  async function handleLogout() {
    await api.logout();
    setUser(null);
    setSpaces([]);
    setActiveTab("chat");
  }

  if (booting) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-xs text-slate-500">
        正在连接 维拉（WikiVela）服务...
      </div>
    );
  }

  if (!user) {
    return <LoginPage onLoggedIn={(u) => void handleLoggedIn(u)} />;
  }

  return (
    <div className="h-screen flex flex-col overflow-hidden bg-slate-50">
      <TopNav
        user={user}
        health={health}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        onLogout={() => void handleLogout()}
      />
      {activeTab === "chat" ? (
        <ChatWorkspace user={user} spaces={spaces} />
      ) : (
        <GovernancePanel
          user={user}
          spaces={spaces}
          onSpacesChanged={loadWorkspaceMeta}
        />
      )}
    </div>
  );
}
