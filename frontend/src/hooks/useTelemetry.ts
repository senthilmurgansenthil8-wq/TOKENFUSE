import { useQuery } from '@tanstack/react-query';
import { telemetryService } from '@/services/telemetryService';
import { useAppState } from './useAppState';

function useRefetchInterval(): number | false {
  const { preferences } = useAppState();
  return preferences.autoRefreshSeconds > 0 ? preferences.autoRefreshSeconds * 1000 : false;
}

export function useDashboardSummary() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'summary', timeRange, useMockData],
    queryFn: () => telemetryService.getSummary(timeRange, useMockData),
    refetchInterval,
  });
}

export function useTokenAnalytics() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'tokens', timeRange, useMockData],
    queryFn: () => telemetryService.getTokenAnalytics(timeRange, useMockData),
    refetchInterval,
  });
}

export function useCostAnalytics() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'costs', timeRange, useMockData],
    queryFn: () => telemetryService.getCostAnalytics(timeRange, useMockData),
    refetchInterval,
  });
}

export function useMonitoringRequests() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'requests', timeRange, useMockData],
    queryFn: () => telemetryService.getMonitoringRequests(timeRange, useMockData),
    refetchInterval,
  });
}

export function useLoops() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'loops', timeRange, useMockData],
    queryFn: () => telemetryService.getLoops(timeRange, useMockData),
    refetchInterval,
  });
}

export function useAlerts() {
  const { timeRange, useMockData } = useAppState();
  const refetchInterval = useRefetchInterval();
  return useQuery({
    queryKey: ['telemetry', 'alerts', timeRange, useMockData],
    queryFn: () => telemetryService.getAlerts(timeRange, useMockData),
    refetchInterval,
  });
}
