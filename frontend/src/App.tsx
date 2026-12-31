import { Navigate, Route, Routes } from 'react-router-dom';
import { AppStateProvider } from '@/hooks/useAppState';
import { ErrorBoundary } from '@/components/layout/ErrorBoundary';
import { DashboardLayout } from '@/components/layout/DashboardLayout';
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

export function App() {
  return (
    <ErrorBoundary>
      <AppStateProvider>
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
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </AppStateProvider>
    </ErrorBoundary>
  );
}

export default App;
