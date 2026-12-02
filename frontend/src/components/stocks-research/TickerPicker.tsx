import { useEffect, useRef, useState } from "react";
import { useSymbolSearch } from "@/api/stocksResearchHooks";
import type { StockMarket, SymbolMatch } from "@/api/stocksResearchTypes";

export interface PickedStock {
  ticker: string;
  name?: string;
}

/** Search by company name or ticker; picked stocks show as removable chips.
 *  Enter adds the typed text as raw ticker(s) (comma/space separated). */
export function TickerPicker({
  market,
  value,
  onChange,
  max = 100,
}: {
  market: StockMarket;
  value: PickedStock[];
  onChange: (v: PickedStock[]) => void;
  max?: number;
}) {
  const [text, setText] = useState("");
  const [debounced, setDebounced] = useState("");
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(text), 300);
    return () => window.clearTimeout(t);
  }, [text]);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const search = useSymbolSearch(debounced, market);
  const have = new Set(value.map((v) => v.ticker));
  const matches = (search.data ?? []).filter((m) => !have.has(m.ticker));

  function add(items: PickedStock[]) {
    const next = [...value];
    for (const it of items) {
      const t = it.ticker.trim().toUpperCase().replace(/\.NS$/, "");
      if (t && !next.some((n) => n.ticker === t) && next.length < max) next.push({ ticker: t, name: it.name });
    }
    onChange(next);
    setText("");
    setDebounced("");
    setHi(0);
  }

  function pick(m: SymbolMatch) {
    add([{ ticker: m.ticker, name: m.name }]);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setHi((h) => Math.min(h + 1, Math.max(matches.length - 1, 0)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHi((h) => Math.max(h - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (open && matches[hi] && debounced === text) pick(matches[hi]);
      else add(text.split(/[\s,]+/).filter(Boolean).map((t) => ({ ticker: t })));
    } else if (e.key === "Backspace" && !text && value.length) {
      onChange(value.slice(0, -1));
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  }

  return (
    <div ref={boxRef} className="ticker-picker">
      <div className="ticker-picker-box">
        {value.map((v) => (
          <span key={v.ticker} className="ticker-chip" title={v.name ?? v.ticker}>
            {v.ticker}
            <button
              type="button"
              aria-label={`Remove ${v.ticker}`}
              onClick={() => onChange(value.filter((x) => x.ticker !== v.ticker))}
            >
              ×
            </button>
          </span>
        ))}
        <input
          aria-label={`Search ${market} stocks`}
          placeholder={
            value.length ? "Add more…" : market === "NSE" ? "Type a name or ticker, e.g. Reliance, TCS" : "e.g. Apple, MSFT, JPMorgan"
          }
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setHi(0);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKeyDown}
        />
      </div>
      {open && text.trim().length >= 2 && (
        <div className="ticker-suggest" role="listbox">
          {search.isFetching && matches.length === 0 ? (
            <div className="ticker-suggest-note">Searching…</div>
          ) : matches.length === 0 ? (
            <div className="ticker-suggest-note">No match. Press Enter to add “{text.trim().toUpperCase()}” as a ticker.</div>
          ) : (
            matches.map((m, i) => (
              <div
                key={m.yahoo_symbol}
                role="option"
                aria-selected={i === hi}
                className={`ticker-suggest-item ${i === hi ? "hi" : ""}`}
                onMouseEnter={() => setHi(i)}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(m);
                }}
              >
                <strong>{m.ticker}</strong>
                <span>{m.name}</span>
                <em>{m.exchange ?? ""}</em>
              </div>
            ))
          )}
        </div>
      )}
      <div className="ticker-picker-count">
        {value.length}/{max} selected
        {value.length > 0 && (
          <button type="button" className="sm ghost" onClick={() => onChange([])}>
            Clear
          </button>
        )}
      </div>
    </div>
  );
}
