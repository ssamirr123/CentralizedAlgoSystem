// Polls a running scan every 2s and stops once it is COMPLETED/FAILED.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as api from "./stocksResearch";
import { isTerminal } from "./stocksResearchTypes";
import type { ScanRequest, StockMarket } from "./stocksResearchTypes";

const POLL_MS = 2000;

export const useStocksResearchConfig = () =>
  useQuery({ queryKey: ["stocks-research", "config"], queryFn: api.getStocksResearchConfig });

export const useLatestScan = (market: StockMarket) =>
  useQuery({ queryKey: ["stocks-research", "latest", market], queryFn: () => api.getLatestScan(market) });

export const useScanHistory = (market: StockMarket) =>
  useQuery({ queryKey: ["stocks-research", "history", market], queryFn: () => api.listScans(market) });

export const useScan = (scanId: string | null) =>
  useQuery({
    queryKey: ["stocks-research", "scan", scanId],
    queryFn: () => api.getScan(scanId as string),
    enabled: !!scanId,
    refetchInterval: (q) => (q.state.data && isTerminal(q.state.data.status) ? false : POLL_MS),
  });

export const useSubmitScan = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ScanRequest) => api.submitScan(body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["stocks-research", "history"] }),
  });
};

export const useSymbolSearch = (q: string, market: StockMarket) =>
  useQuery({
    queryKey: ["stocks-research", "search", market, q.trim().toLowerCase()],
    queryFn: () => api.searchSymbols(q.trim(), market),
    enabled: q.trim().length >= 2,
    staleTime: 10 * 60_000,
  });
