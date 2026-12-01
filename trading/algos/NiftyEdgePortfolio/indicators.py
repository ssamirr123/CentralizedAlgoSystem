"""
Batch indicators on a list of bars, identical to the P44 backtest
(NIFTY_DTE_EDGE_RESEARCH/code/p44_upsurge_option_buying.py). Wilder smoothing is seeded
with the simple mean of the first n values, so a longer history converges to the same values.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _wilder(x, n):
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    out[n - 1] = np.nanmean(x[:n])
    for i in range(n, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def compute(h, l, c, st_period=10, st_mult=3.0, bb_len=20, bb_k=2.0, rsi_len=14, wr_len=14, adx_len=14) -> dict:
    """Returns arrays: st_up (bool), rsi, bbu, bbl, wr, adx - one value per bar."""
    h, l, c = (np.asarray(x, dtype=float) for x in (h, l, c))
    N = len(c)
    tr = np.r_[h[0] - l[0], np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))] if N else np.array([])
    # Supertrend
    atr = _wilder(tr, st_period)
    mid = (h + l) / 2
    ub, lb = mid + st_mult * atr, mid - st_mult * atr
    fu, fl = ub.copy(), lb.copy()
    dr = np.ones(N, int)
    for i in range(st_period, N):
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        dr[i] = 1 if (dr[i - 1] == -1 and c[i] > fu[i - 1]) else (-1 if (dr[i - 1] == 1 and c[i] < fl[i - 1]) else dr[i - 1])
    # RSI (Wilder)
    dc = np.diff(c, prepend=c[0]) if N else np.array([])
    up, dn = _wilder(np.maximum(dc, 0), rsi_len), _wilder(np.maximum(-dc, 0), rsi_len)
    rsi = 100 - 100 / (1 + up / np.where(dn == 0, 1e-9, dn))
    # Bollinger (population std) and Williams %R
    s = pd.Series(c)
    m = s.rolling(bb_len).mean()
    sd = s.rolling(bb_len).std(ddof=0)
    hh = pd.Series(h).rolling(wr_len).max()
    ll = pd.Series(l).rolling(wr_len).min()
    wr = ((hh - c) / (hh - ll).replace(0, np.nan) * -100).values
    # ADX (Wilder)
    upm = np.r_[0, h[1:] - h[:-1]] if N else np.array([])
    dnm = np.r_[0, l[:-1] - l[1:]] if N else np.array([])
    pdm = np.where((upm > dnm) & (upm > 0), upm, 0)
    mdm = np.where((dnm > upm) & (dnm > 0), dnm, 0)
    atr14 = _wilder(tr, adx_len)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * _wilder(pdm, adx_len) / atr14
        mdi = 100 * _wilder(mdm, adx_len) / atr14
        dx = np.nan_to_num(100 * abs(pdi - mdi) / np.where((pdi + mdi) == 0, 1e-9, pdi + mdi))
    adx = np.full(N, np.nan)
    start = 2 * adx_len - 1
    if N > start:
        adx[start] = dx[adx_len:start + 1].mean()
        for i in range(start + 1, N):
            adx[i] = (adx[i - 1] * (adx_len - 1) + dx[i]) / adx_len
    return dict(st_up=dr == 1, rsi=rsi, bbu=(m + bb_k * sd).values, bbl=(m - bb_k * sd).values, wr=wr, adx=adx)


def classic_pivots(h: float, l: float, c: float):
    """Traditional floor pivots from the previous session: (R1, S1)."""
    p = (h + l + c) / 3
    return 2 * p - l, 2 * p - h


class Runner:
    """Indicator state after a fixed history, extended with today's bars without recomputing the history.
    last(H, L, C) on today's bars returns exactly what compute(history + today)[-1] returns."""

    def __init__(self, H, L, C, st_period=10, st_mult=3.0, bb_len=20, bb_k=2.0, rsi_len=14, wr_len=14, adx_len=14):
        self.p = dict(st_period=st_period, st_mult=st_mult, bb_len=bb_len, bb_k=bb_k, rsi_len=rsi_len, wr_len=wr_len, adx_len=adx_len)
        h, l, c = (np.asarray(x, dtype=float) for x in (H, L, C))
        n = len(c)
        if n < max(2 * adx_len, st_period, bb_len, wr_len) + 1:
            raise ValueError("history too short for the indicators")
        tr = np.r_[h[0] - l[0], np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))]
        atr = _wilder(tr, st_period)
        mid = (h + l) / 2
        ub, lb = mid + st_mult * atr, mid - st_mult * atr
        fu, fl = ub.copy(), lb.copy()
        dr = np.ones(n, int)
        for i in range(st_period, n):
            fu[i] = ub[i] if (ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
            fl[i] = lb[i] if (lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
            dr[i] = 1 if (dr[i - 1] == -1 and c[i] > fu[i - 1]) else (-1 if (dr[i - 1] == 1 and c[i] < fl[i - 1]) else dr[i - 1])
        dc = np.diff(c, prepend=c[0])
        up, dn = _wilder(np.maximum(dc, 0), rsi_len), _wilder(np.maximum(-dc, 0), rsi_len)
        upm = np.r_[0, h[1:] - h[:-1]]
        dnm = np.r_[0, l[:-1] - l[1:]]
        pdm = np.where((upm > dnm) & (upm > 0), upm, 0)
        mdm = np.where((dnm > upm) & (dnm > 0), dnm, 0)
        atr14, spd, smd = _wilder(tr, adx_len), _wilder(pdm, adx_len), _wilder(mdm, adx_len)
        with np.errstate(divide="ignore", invalid="ignore"):
            pdi, mdi = 100 * spd / atr14, 100 * smd / atr14
            dx = np.nan_to_num(100 * abs(pdi - mdi) / np.where((pdi + mdi) == 0, 1e-9, pdi + mdi))
        start = 2 * adx_len - 1
        adx = dx[adx_len:start + 1].mean()
        for i in range(start + 1, n):
            adx = (adx * (adx_len - 1) + dx[i]) / adx_len
        self.s = dict(h=h[-1], l=l[-1], c=c[-1], atr=atr[-1], fu=fu[-1], fl=fl[-1], dr=int(dr[-1]), up=up[-1], dn=dn[-1],
                      atr14=atr14[-1], spd=spd[-1], smd=smd[-1], adx=adx)
        self.tail_c = list(c[-(bb_len - 1):])
        self.tail_h = list(h[-(wr_len - 1):])
        self.tail_l = list(l[-(wr_len - 1):])

    def last(self, H, L, C) -> dict:
        """Values at the last of today's bars (H/L/C = today's bars so far, oldest first)."""
        p, s = self.p, dict(self.s)
        n_st, n_r, n_a = p["st_period"], p["rsi_len"], p["adx_len"]
        for h, l, c in zip(H, L, C):
            tr = max(h - l, abs(h - s["c"]), abs(l - s["c"]))
            atr = (s["atr"] * (n_st - 1) + tr) / n_st
            mid = (h + l) / 2
            ub, lb = mid + p["st_mult"] * atr, mid - p["st_mult"] * atr
            fu = ub if (ub < s["fu"] or s["c"] > s["fu"]) else s["fu"]
            fl = lb if (lb > s["fl"] or s["c"] < s["fl"]) else s["fl"]
            dr = 1 if (s["dr"] == -1 and c > s["fu"]) else (-1 if (s["dr"] == 1 and c < s["fl"]) else s["dr"])
            d = c - s["c"]
            up = (s["up"] * (n_r - 1) + max(d, 0)) / n_r
            dn = (s["dn"] * (n_r - 1) + max(-d, 0)) / n_r
            upm, dnm = h - s["h"], s["l"] - l
            pdm = upm if (upm > dnm and upm > 0) else 0.0
            mdm = dnm if (dnm > upm and dnm > 0) else 0.0
            atr14 = (s["atr14"] * (n_a - 1) + tr) / n_a
            spd = (s["spd"] * (n_a - 1) + pdm) / n_a
            smd = (s["smd"] * (n_a - 1) + mdm) / n_a
            pdi, mdi = 100 * spd / atr14, 100 * smd / atr14
            den = pdi + mdi
            dx = 100 * abs(pdi - mdi) / (den if den != 0 else 1e-9)
            adx = (s["adx"] * (n_a - 1) + dx) / n_a
            s.update(h=h, l=l, c=c, atr=atr, fu=fu, fl=fl, dr=dr, up=up, dn=dn, atr14=atr14, spd=spd, smd=smd, adx=adx)
        cc = (self.tail_c + list(C))[-p["bb_len"]:]
        hh = (self.tail_h + list(H))[-p["wr_len"]:]
        ll = (self.tail_l + list(L))[-p["wr_len"]:]
        m = float(np.mean(cc))
        sd = float(np.std(cc))
        rng = max(hh) - min(ll)
        return dict(st_up=s["dr"] == 1, rsi=100 - 100 / (1 + s["up"] / (s["dn"] if s["dn"] != 0 else 1e-9)),
                    bbu=m + p["bb_k"] * sd, bbl=m - p["bb_k"] * sd,
                    wr=(max(hh) - s["c"]) / rng * -100 if rng else float("nan"), adx=s["adx"])
