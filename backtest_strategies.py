"""
Портфельный бэктест на архивных CSV (history_*.csv рядом с файлом). Ключи и биржа не нужны.
Запуск:  python backtest_strategies.py

Использует те же функции, что и бот (OptimizedStrategy.py), поэтому результаты = поведение бота.
Портфель: капитал поровну на все бумаги (1/N на бумагу); стратегия решает, какая часть этой доли в акциях.
Сигнал по закрытой свече -> сделка по open следующей; издержки 0.15 % на каждое изменение позиции.
«Сделки частями»: покупка на 100/80/50 % свободных денег или продажа 100/80/50 % акций по силе сигнала.
2025 — период подбора параметров; 2026 — проверка (при выборе не использовался).
"""
import glob, os, sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from OptimizedStrategy import (to_bars, donchian_positions, rotation_weights, ENSEMBLE_VARIANTS, scaled_actions)

COST = 0.0015
PERIODS = [("2025 (подбор)", "2025-01-01", "2026-01-01"), ("2026 (проверка)", "2026-01-01", "2027-01-01"),
           ("2026 июль–ноябрь", "2026-07-01", "2027-01-01")]


def bar_returns(bars, pos):
    """Доходности по барам при позиции pos (решённой на закрытии бара), с издержками."""
    o = bars["open"].values
    r = np.r_[o[1:] / o[:-1] - 1, 0.0]
    held = np.r_[0.0, pos[:-1]]
    turn = np.abs(np.diff(np.r_[0.0, held]))
    s = pd.Series(held * r - turn * COST, index=bars.index)
    return (1 + s).groupby(s.index.normalize()).prod() - 1          # в дневные


def scaled_returns(bars, act):
    """Под-счёт «деньги + акции»: +x — купить на долю x свободных денег, -y — продать долю y акций.
    Решение на закрытии бара, исполнение по open следующего. Возвращает дневные доходности счёта."""
    o, c = bars["open"].values, bars["close"].values
    cash, sh, pend = 1.0, 0.0, 0.0
    eq = np.empty(len(o))
    for i in range(len(o)):
        if pend > 0:
            buy = cash * pend; cash -= buy; sh += buy * (1 - COST) / o[i]
        elif pend < 0:
            q = sh * (-pend); sh -= q; cash += q * o[i] * (1 - COST)
        pend = act[i]
        eq[i] = cash + sh * c[i]
    e = pd.Series(eq, index=bars.index)
    d = e.groupby(e.index.normalize()).last()
    return d.pct_change().fillna(d.iloc[0] - 1)


# ---------- исходная TechnicalStrategy (5 мин) ----------
def ema(s, n):
    x = s.astype(float).copy(); x.iloc[: n - 1] = np.nan; x.iloc[n - 1] = s.iloc[:n].mean()
    return x.iloc[n - 1:].ewm(span=n, adjust=False).mean().reindex(s.index)


def original_positions(b):
    c = b["close"]
    e200 = ema(c, 200); m = ema(c, 12) - ema(c, 26)
    v = m.dropna(); ms = pd.Series(np.nan, index=m.index); ms.loc[v.index] = ema(v.reset_index(drop=True), 9).values
    ll, hh = b["low"].rolling(14).min(), b["high"].rolling(14).max()
    k = (100 * (c - ll) / (hh - ll).where(hh != ll, np.finfo(float).eps)).rolling(3).mean()
    up = (m.shift() <= ms.shift()) & (m > ms); dn = (m.shift() >= ms.shift()) & (m < ms)
    buy = ((c > e200) & up & (k < 25)).values; sell = ((c < e200) & dn & (k > 75)).values
    pos = np.zeros(len(c)); inpos = False
    for i in range(len(c)):
        if not inpos and buy[i]: inpos = True
        elif inpos and sell[i]: inpos = False
        pos[i] = inpos
    return pos


def metrics(R, a, b):
    tz = R.index.tz
    R = R[(R.index >= pd.Timestamp(a, tz=tz)) & (R.index < pd.Timestamp(b, tz=tz))]
    e = (1 + R).cumprod(); e = pd.concat([pd.Series([1.0]), e.reset_index(drop=True)])
    r = e.pct_change().dropna()
    return e.iloc[-1] - 1, (e / e.cummax() - 1).min(), (r.mean() / r.std() * np.sqrt(250) if r.std() > 0 else 0)


if __name__ == "__main__":
    raw = {}
    for p in sorted(glob.glob(os.path.join(HERE, "history_*.csv"))):
        df = pd.read_csv(p); df["date"] = pd.to_datetime(df["date"])
        raw[os.path.basename(p)[8:-4]] = df
    T = list(raw)
    H = {t: to_bars(raw[t], "60min") for t in T}
    Dd = {t: to_bars(raw[t], "1D") for t in T}

    per_ticker = {
        "Купить и держать": {t: bar_returns(Dd[t], np.ones(len(Dd[t]))) for t in T},
        "Исходная 5м (EMA+MACD+Stoch)": {t: bar_returns(raw[t].set_index("date"), original_positions(raw[t].set_index("date"))) for t in T},
        "Пробой 50/10": {t: bar_returns(H[t], donchian_positions(H[t], 50, 10)) for t in T},
        "Пробой 50/10 + трейлинг 5 ATR": {t: bar_returns(H[t], donchian_positions(H[t], 50, 10, 5)) for t in T},
        "★ Ансамбль 10 пробоев": {t: bar_returns(H[t], np.mean([donchian_positions(H[t], *v) for v in ENSEMBLE_VARIANTS], axis=0)) for t in T},
    }
    W = {t: np.mean([donchian_positions(H[t], *v) for v in ENSEMBLE_VARIANTS], axis=0) for t in T}
    per_ticker["Ансамбль, сделки частями"] = {t: scaled_returns(H[t], scaled_actions(W[t])) for t in T}
    port = {k: pd.DataFrame(v).sort_index().fillna(0).mean(axis=1) for k, v in per_ticker.items()}

    # ротация: топ-4 по доходу за 20 дней, ежедневно
    C = pd.DataFrame({t: Dd[t]["close"] for t in T}).sort_index().ffill()
    O = pd.DataFrame({t: Dd[t]["open"] for t in T}).sort_index().reindex(C.index).ffill()
    W = rotation_weights(C, 20, 4)
    held = W.shift(1).fillna(0)
    turn = held.diff().abs().sum(axis=1).fillna(held.abs().sum(axis=1))
    port["Ротация топ-4 / 20 дней"] = ((O.shift(-1) / O - 1).fillna(0) * held).sum(axis=1) - turn * COST

    print(f"\n{'Стратегия (портфель из ' + str(len(T)) + ' бумаг)':40s}" + "".join(f"{p[0]:>30s}" for p in PERIODS))
    print(f"{'':40s}" + "".join(f"{'доход':>10s}{'просадка':>10s}{'Шарп':>10s}" for _ in PERIODS))
    for name, R in port.items():
        line = f"{name:40s}"
        for _, a, b in PERIODS:
            r, d, s = metrics(R, a, b)
            line += f"{100*r:9.1f}%{100*d:9.1f}%{s:10.2f}"
        print(line)

    print("\n2026 по бумагам (доход):")
    names = ["Купить и держать", "Пробой 50/10 + трейлинг 5 ATR", "★ Ансамбль 10 пробоев", "Ансамбль, сделки частями"]
    print(f"{'бумага':10s}" + "".join(f"{n[:22]:>24s}" for n in names))
    for t in T:
        line = f"{t:10s}"
        for n in names:
            r, _, _ = metrics(per_ticker[n][t], "2026-01-01", "2027-01-01")
            line += f"{100*r:23.1f}%"
        print(line)
