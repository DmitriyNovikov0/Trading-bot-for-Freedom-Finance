"""
Торговые стратегии для акций KASE (только покупки, без шортов).
Подобраны на 2025 г., проверены на 2026 г. по 8 акциям — см. OPTIMIZATION_REPORT.md.

  1. DonchianEnsembleStrategy  — ансамбль 10 вариантов пробоя канала с трейлинг-стопом (рекомендуется)
  2. DonchianBreakoutStrategy  — один вариант пробоя канала (проще)
  3. MomentumRotationStrategy  — ротация: держать 4 самые сильные бумаги (только для растущего рынка)
  4. DonchianScaledStrategy    — ансамбль с покупкой/продажей частями по силе сигнала
                                 (>70 % -> 100 %, 50–70 % -> 80 %, 30–50 % -> 50 %, <30 % -> ничего)

Позиции вычисляются из истории котировок (а не из памяти), поэтому перезапуск бота ничего не ломает.
Бэктест (backtest_strategies.py) использует эти же функции — результаты совпадают с поведением бота.
"""
import logging
import numpy as np
import pandas as pd

# 10 лучших вариантов по 2025 г. (устойчивость в обеих половинах года): (вход, выход, трейлинг в ATR)
ENSEMBLE_VARIANTS = [(20, 20, 5), (20, 0, 3), (20, 20, 3), (50, 20, 5), (50, 0, 5),
                     (20, 10, 5), (50, 10, 5), (20, 0, 5), (50, 0, 3), (50, 20, 3)]


# ----------------------------------------------------------------- общие функции
def prepare(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in ["open", "high", "low", "close", "volume"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date")


def to_bars(df: pd.DataFrame, rule: str = "60min") -> pd.DataFrame:
    g = df.set_index("date").resample(rule, closed="left", label="left")
    return pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(),
                         "low": g["low"].min(), "close": g["close"].last()}).dropna()


def closed_bars(df: pd.DataFrame, rule: str = "60min") -> pd.DataFrame:
    """Бары без последнего: в нём лежит текущая (формирующаяся) 5-мин свеча."""
    return to_bars(df, rule).iloc[:-1]


def atr(bars: pd.DataFrame, n: int = 14) -> np.ndarray:
    c, h, l = bars["close"].values, bars["high"].values, bars["low"].values
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.c_[h - l, np.abs(h - pc), np.abs(l - pc)], axis=1)
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False).mean().values


def donchian_positions(bars: pd.DataFrame, n_in: int, n_out: int = 0, trail_atr: float | None = None) -> np.ndarray:
    """Позиция (0/1) на закрытии каждого бара.
    Вход: close > max(high) за n_in предыдущих баров.
    Выход: close < min(low) за n_out предыдущих баров (если n_out > 0)
           или close < максимум close с момента входа − trail_atr × ATR(14) (если задан)."""
    c = bars["close"].values
    up = bars["high"].rolling(n_in).max().shift().values
    dn = bars["low"].rolling(n_out).min().shift().values if n_out else np.full(len(c), -np.inf)
    a = atr(bars) if trail_atr else None
    pos = np.zeros(len(c)); inpos = False; peak = 0.0
    for i in range(len(c)):
        if not inpos:
            if c[i] > up[i]:
                inpos, peak = True, c[i]
        else:
            peak = max(peak, c[i])
            if c[i] < dn[i] or (trail_atr and c[i] < peak - trail_atr * a[i]):
                inpos = False
        pos[i] = 1.0 if inpos else 0.0
    return pos


def rotation_weights(daily_close: pd.DataFrame, look: int = 20, k: int = 4) -> pd.DataFrame:
    """Веса на закрытии каждого дня: равные доли (1/k) в k бумагах с наибольшим доходом за look дней."""
    mom = daily_close.ffill() / daily_close.ffill().shift(look) - 1
    W = pd.DataFrame(0.0, index=daily_close.index, columns=daily_close.columns)
    for d in daily_close.index[look:]:
        top = mom.loc[d].dropna().sort_values(ascending=False).index[:k]
        W.loc[d, top] = 1.0 / k
    return W


# правило частичных сделок: (порог силы, доля, сравнение)
SCALE_RULE = [(0.7, 1.0, "gt"), (0.5, 0.8, "ge"), (0.3, 0.5, "ge")]


def scaled_size(strength: float, rule=SCALE_RULE) -> float:
    """Сила сигнала (0..1) -> доля сделки: >70 % -> 1.0; 50–70 % -> 0.8; 30–50 % -> 0.5; <30 % -> 0."""
    for thr, frac, op in rule:
        if (strength > thr + 1e-9) if op == "gt" else (strength >= thr - 1e-9):
            return frac
    return 0.0


def scaled_actions(w: np.ndarray, rule=SCALE_RULE) -> np.ndarray:
    """По голосам ансамбля w (доля вариантов «за покупку») на закрытии каждого бара:
    +x — купить на долю x свободных денег (сила покупки = w, когда голосов «за» стало больше);
    -y — продать долю y акций (сила продажи = 1 - w, когда голосов «за» стало меньше)."""
    a = np.zeros(len(w))
    for i in range(1, len(w)):
        if w[i] > w[i - 1]:
            a[i] = scaled_size(w[i], rule)
        elif w[i] < w[i - 1]:
            a[i] = -scaled_size(1 - w[i], rule)
    return a


class _SignalDedup:
    def __init__(self):
        self._last = {}

    def seen(self, ticker, bar_time) -> bool:
        if self._last.get(ticker) == bar_time:
            return True
        self._last[ticker] = bar_time
        return False


# ----------------------------------------------------------------- 1. Ансамбль (рекомендуется)
class DonchianEnsembleStrategy:
    """
    Доля капитала в бумаге = доля из 10 вариантов пробоя, которые сейчас «в позиции» (0 %, 10 %, … 100 %).
    BUY — доля выросла (докупить до target_weight), SELL — доля снизилась (продать до target_weight).
    Позиция набирается и сбрасывается частями — это сглаживает ошибки отдельных вариантов.
    """

    def __init__(self, variants=ENSEMBLE_VARIANTS, timeframe="60min"):
        self.variants = variants
        self.timeframe = timeframe
        self.min_candles_required = 1000
        self._dedup = _SignalDedup()

    def target_weights(self, bars: pd.DataFrame) -> np.ndarray:
        return np.mean([donchian_positions(bars, *v) for v in self.variants], axis=0)

    def analyze_market(self, full_dataframe: pd.DataFrame, ticker: str = "default") -> tuple:
        if len(full_dataframe) < self.min_candles_required:
            logging.warning(f"[{ticker}] Недостаточно данных: {len(full_dataframe)} < {self.min_candles_required}")
            return "HOLD", {}
        bars = closed_bars(prepare(full_dataframe), self.timeframe)
        if len(bars) < 60:
            return "HOLD", {}
        w = self.target_weights(bars)
        new, old = float(w[-1]), float(w[-2])
        ind = {"price": float(bars["close"].iloc[-1]), "target_weight": new, "prev_weight": old,
               "bar": str(bars.index[-1]), "strategy": "Ансамбль пробоев (10 вариантов)",
               "reason": f"доля в позиции {old:.0%} → {new:.0%}"}
        logging.info(f"[{ticker}] {ind['bar']}: цена={ind['price']:.2f}, доля {old:.0%} -> {new:.0%}")
        if new == old or self._dedup.seen(ticker, bars.index[-1]):
            return "HOLD", ind
        return ("BUY" if new > old else "SELL"), ind


# ----------------------------------------------------------------- 4. Частями по силе сигнала
class DonchianScaledStrategy(DonchianEnsembleStrategy):
    """
    Тот же ансамбль из 10 вариантов пробоя, но сделки частями по силе сигнала:
      сила покупки = доля вариантов «за» (когда она выросла),
      сила продажи = доля вариантов «против» (когда доля «за» снизилась).
      >70 % -> купить на 100 % свободных денег / продать 100 % акций
      50–70 % -> 80 %;   30–50 % -> 50 %;   <30 % -> ничего не делать.
    ind["action_fraction"] — какую долю свободных денег потратить (BUY) или какую долю акций продать (SELL).
    """

    def analyze_market(self, full_dataframe: pd.DataFrame, ticker: str = "default") -> tuple:
        if len(full_dataframe) < self.min_candles_required:
            logging.warning(f"[{ticker}] Недостаточно данных: {len(full_dataframe)} < {self.min_candles_required}")
            return "HOLD", {}
        bars = closed_bars(prepare(full_dataframe), self.timeframe)
        if len(bars) < 60:
            return "HOLD", {}
        w = self.target_weights(bars)
        act = float(scaled_actions(w[-2:])[-1])
        new, old = float(w[-1]), float(w[-2])
        strength = new if new > old else 1 - new
        ind = {"price": float(bars["close"].iloc[-1]), "target_weight": new, "prev_weight": old,
               "bar": str(bars.index[-1]), "strategy": "Ансамбль пробоев, сделки частями",
               "signal_strength": strength if new != old else 0.0, "action_fraction": abs(act)}
        if act == 0 or self._dedup.seen(ticker, bars.index[-1]):
            return "HOLD", ind
        if act > 0:
            ind["reason"] = f"сила покупки {strength:.0%} (голосов «за» {old:.0%} → {new:.0%})"
            ind["action"] = f"купить на {act:.0%} свободных средств"
            return "BUY", ind
        ind["reason"] = f"сила продажи {strength:.0%} (голосов «за» {old:.0%} → {new:.0%})"
        ind["action"] = f"продать {-act:.0%} акций позиции"
        return "SELL", ind


# ----------------------------------------------------------------- 2. Один вариант пробоя
class DonchianBreakoutStrategy:
    """BUY — пробой максимума за n_entry часов; SELL — пробой минимума за n_exit часов
    и/или трейлинг-стоп trail_atr × ATR(14) от максимума с момента входа."""

    def __init__(self, n_entry=50, n_exit=10, trail_atr=5, timeframe="60min"):
        self.n_entry, self.n_exit, self.trail_atr = n_entry, n_exit, trail_atr
        self.timeframe = timeframe
        self.min_candles_required = 1000
        self._dedup = _SignalDedup()

    def analyze_market(self, full_dataframe: pd.DataFrame, ticker: str = "default") -> tuple:
        if len(full_dataframe) < self.min_candles_required:
            logging.warning(f"[{ticker}] Недостаточно данных: {len(full_dataframe)} < {self.min_candles_required}")
            return "HOLD", {}
        bars = closed_bars(prepare(full_dataframe), self.timeframe)
        if len(bars) < self.n_entry + 2:
            return "HOLD", {}
        pos = donchian_positions(bars, self.n_entry, self.n_exit, self.trail_atr)
        new, old = float(pos[-1]), float(pos[-2])
        upper = float(bars["high"].rolling(self.n_entry).max().shift().iloc[-1])
        ind = {"price": float(bars["close"].iloc[-1]), "target_weight": new, "prev_weight": old,
               "channel_high": upper, "bar": str(bars.index[-1]),
               "strategy": f"Пробой {self.n_entry}/{self.n_exit}" + (f", трейлинг {self.trail_atr} ATR" if self.trail_atr else "")}
        if new == old or self._dedup.seen(ticker, bars.index[-1]):
            return "HOLD", ind
        ind["reason"] = f"пробой максимума за {self.n_entry} ч" if new > old else "выход: пробой минимума / трейлинг-стоп"
        return ("BUY" if new > old else "SELL"), ind


# ----------------------------------------------------------------- 3. Ротация
class MomentumRotationStrategy:
    """Раз в день держать k бумаг с наибольшим доходом за look дней (равными долями).
    Сильна на растущем рынке (2025: +85 %), на боковом слаба (2026: ≈ +3 %, просадка −12 %).
    analyze_portfolio(dict ticker -> 5-мин DataFrame) -> dict ticker -> целевая доля капитала."""

    def __init__(self, look=20, k=4):
        self.look, self.k = look, k

    def analyze_portfolio(self, dataframes: dict) -> dict:
        closes = {}
        for t, df in dataframes.items():
            d = to_bars(prepare(df), "1D")
            today = pd.Timestamp.now(tz=d.index.tz).normalize() if d.index.tz is not None else pd.Timestamp.now().normalize()
            closes[t] = d.loc[d.index < today, "close"]      # только закрытые дни
        C = pd.DataFrame(closes).sort_index()
        if len(C) <= self.look:
            return {t: 0.0 for t in dataframes}
        return rotation_weights(C, self.look, self.k).iloc[-1].to_dict()


def format_signal_message(ticker: str, signal: str, ind: dict, candles: int) -> str:
    """Текст для Telegram (замена старого шаблона с EMA/MACD/Stochastic)."""
    emoji = "🟢" if signal == "BUY" else "🔴"
    return (
        f"{emoji} <b>СИГНАЛ: {signal} [{ticker}]</b>\n"
        f"<i>{ind.get('strategy', '')}</i>\n\n"
        f"💰 <b>Цена закрытия часовой свечи:</b> <code>{ind['price']:.2f}</code>\n"
        f"📌 <b>Причина:</b> {ind.get('reason', '')}\n"
        + (f"👉 <b>Действие:</b> {ind['action']}\n\n" if "action" in ind else
           f"⚖️ <b>Целевая доля капитала в бумаге:</b> {ind.get('prev_weight', 0):.0%} → <b>{ind.get('target_weight', 0):.0%}</b>\n\n") +
        f"⏱ <i>Свеча {ind['bar']}, 5-мин свечей в базе: {candles}</i>"
    )
