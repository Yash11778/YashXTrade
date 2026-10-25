"""
Quant research + models for NSE intraday.

research.py  – builds a daily panel from data_daily/, computes features that
               are known at 9:15 AM, and measures out-of-sample how well they
               predict that day's open-to-close return (walk-forward
               Fama–MacBeth, rank IC, calibration, after-cost returns).
"""
