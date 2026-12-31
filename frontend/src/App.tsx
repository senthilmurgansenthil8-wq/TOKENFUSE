import { Navigate, Route, Routes } from 'react-router-dom';
import { AppStateProvider } from '@/hooks/useAppState';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { ErrorBoundary } from '@/components/layout/ErrorBoundary';
import { DashboardLayout } from '@/components/layout/DashboardLayout';
import { AuthPage } from '@/pages/AuthPage';
import { OverviewPage } from '@/pages/OverviewPage';
import { AiChatPage } from '@/pages/AiChatPage';
import { TokenAnalyticsPage } from '@/pages/TokenAnalyticsPage';
import { ApiMonitoringPage } from '@/pages/ApiMonitoringPage';
import { CostAnalyticsPage } from '@/pages/CostAnalyticsPage';
import { BudgetPage } from '@/pages/BudgetPage';
import { LoopDetectionPage } from '@/pages/LoopDetectionPage';
import { RuntimeProtectionPage } from '@/pages/RuntimeProtectionPage';
import { ComparisonPage } from '@/pages/ComparisonPage';
import { SystemAlertsPage } from '@/pages/SystemAlertsPage';
import { SettingsPage } from '@/pages/SettingsPage';
import { AgentPage } from '@/pages/AgentPage';

function ProtectedRoutes() {
  const { isLoading, isAuthenticated } = useAuth();

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#060608] text-xs text-[#A1A1AA]">
        Verifying session…
      </div>
    );
  }

  if (!isAuthenticated) {
    return <AuthPage />;
  }

  return (
    <Routes>
      <Route element={<DashboardLayout />}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/chat" element={<AiChatPage />} />
        <Route path="/tokens" element={<TokenAnalyticsPage />} />
        <Route path="/monitoring" element={<ApiMonitoringPage />} />
        <Route path="/costs" element={<CostAnalyticsPage />} />
        <Route path="/budget" element={<BudgetPage />} />
        <Route path="/loops" element={<LoopDetectionPage />} />
        <Route path="/protection" element={<RuntimeProtectionPage />} />
        <Route path="/comparison" element={<ComparisonPage />} />
        <Route path="/alerts" element={<SystemAlertsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/agent" element={<AgentPage />} />
        <Route path="/auth/callback" element={<Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <AppStateProvider>
          <ProtectedRoutes />
        </AppStateProvider>
      </AuthProvider>
    </ErrorBoundary>
  );
}

export default App;
