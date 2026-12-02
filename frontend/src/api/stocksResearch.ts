// Stocks Research Engine API client -- 1:1 with trading/stocks_research/router.py.
import { apiRequest } from "./client";
import type {
  ScanRequest,
  ScanRun,
  StockMarket,
  StocksResearchConfig,
  SubmitScanResponse,
  SymbolMatch,
} from "./stocksResearchTypes";

export const getStocksResearchConfig = () => apiRequest<StocksResearchConfig>("/api/stocks-research/config");

export const submitScan = (body: ScanRequest) =>
  apiRequest<SubmitScanResponse>("/api/stocks-research/scans", { method: "POST", body });

export const getScan = (scanId: string) =>
  apiRequest<ScanRun>(`/api/stocks-research/scans/${encodeURIComponent(scanId)}`);

export const getLatestScan = (market: StockMarket) =>
  apiRequest<ScanRun | null>("/api/stocks-research/scans/latest", { query: { market } });

export const listScans = (market?: StockMarket, limit = 15) =>
  apiRequest<ScanRun[]>("/api/stocks-research/scans", { query: { market, limit } });

export const searchSymbols = (q: string, market: StockMarket) =>
  apiRequest<SymbolMatch[]>("/api/stocks-research/search", { query: { q, market, limit: 10 } });
