"""Parametros del indicador V46 (valores por defecto = los del Pine Script).

Se pueden sobrescribir con la variable de entorno V46_PARAMS (JSON), p.ej.:
    V46_PARAMS={"sr_pivot_strength": 8, "breakout_volume_required": false}
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass


@dataclass
class Params:
    # --- Volumen / volatilidad ---
    atr_length: int = 14
    volume_length: int = 20
    volume_threshold: float = 1.50
    displacement_threshold: float = 0.80
    # --- MACD / ADX ---
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    dmi_length: int = 14
    adx_smoothing: int = 14
    adx_threshold: float = 25.0
    # --- Price meter ---
    meter_rsi_length: int = 14
    stoch_length: int = 14
    mfi_length: int = 14
    momentum_length: int = 20
    meter_smoothing: int = 3
    meter_use_mfi: bool = True
    vwap_period: str = "Weekly"  # Daily | Weekly | Monthly
    # --- Soporte / resistencia ---
    sr_pivot_strength: int = 10
    sr_levels_per_side: int = 3
    sr_capacity: int = 160
    sr_lookback: int = 5000
    sr_merge_atr: float = 0.25
    sr_separation_atr: float = 0.50
    sr_minimum_score: float = 15.0
    sr_distance_weight: float = 1.5
    sr_include_daily: bool = True
    sr_include_weekly: bool = True
    sr_include_monthly: bool = True
    reaction_tolerance_atr: float = 0.20
    reaction_minimum_atr: float = 0.35
    reaction_gap: int = 5
    breakout_atr: float = 0.20
    breakout_body_atr: float = 0.35
    breakout_volume_required: bool = True
    breakout_volume_threshold: float = 1.20
    breakout_confirm_bars: int = 2
    retest_window: int = 30
    retest_tolerance_atr: float = 0.25
    retest_close_atr: float = 0.15
    false_breakout_window: int = 10
    # --- Liquidez estimada ---
    detect_minor: bool = True
    detect_major: bool = True
    detect_equal: bool = True
    detect_daily: bool = True
    detect_weekly: bool = True
    detect_monthly: bool = True
    use_volume: bool = True
    use_displacement: bool = True
    minor_strength: int = 3
    major_strength: int = 10
    equal_tolerance: float = 0.15
    liquidity_lookback: int = 7500
    liquidity_capacity: int = 300
    minimum_liquidity_score: float = 0.0
    wick_mode: bool = True  # True = "Wick Touch", False = "Confirmed Close"
    sweep_penetration_atr: float = 0.05
    sweep_rejection_atr: float = 0.10
    box_thickness: float = 0.20
    merge_nearby: bool = True
    merge_atr: float = 0.40
    # --- Divergencia RSI ---
    enable_divergence: bool = True
    divergence_strength: int = 5
    divergence_min_bars: int = 5
    divergence_max_bars: int = 60
    # --- Perfil de volumen ---
    profile_lookback: int = 200
    profile_rows: int = 32
    value_area_percent: float = 70.0

    @classmethod
    def from_env(cls) -> "Params":
        p = cls()
        raw = os.getenv("V46_PARAMS", "").strip()
        if raw:
            for k, v in json.loads(raw).items():
                if hasattr(p, k):
                    setattr(p, k, type(getattr(p, k))(v))
        return p
