"""Synthetic factor observations for offline contracts, never production fallbacks."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend.app.providers.macro.fred import MacroSeries
from backend.app.services.gold_factors import GoldFactorService


class FrozenMacro:
    def __init__(self, as_of: str, mode: str = "vintage"):
        self.as_of, self.mode = pd.Timestamp(as_of), mode

    async def series(self, name, start, end, strict=False):
        if self.mode == "down":
            raise RuntimeError("Synthetic macro unavailable")
        index = pd.bdate_range(end=self.as_of.normalize() - pd.Timedelta(days=1), periods=850, tz="UTC")
        i = np.arange(len(index))
        values = 2 + .1*np.sin(i/17) if name == "real_yield" else 100+np.sin(i/23) if name == "broad_dollar" else 7.2+.01*np.sin(i/31)
        available = index + pd.Timedelta(days=1,hours=1)
        if self.mode == "snapshot":
            available = pd.DatetimeIndex([self.as_of] * len(index))
        frame = pd.DataFrame({"observation_date":index,"available_at":available,"value":values,"vintage_date":index.date.astype(str)})
        return MacroSeries(name,frame,"snapshot_only" if self.mode == "snapshot" else "simulation",
                           self.as_of.to_pydatetime(),"synthetic-fixture")


class FrozenFactorService(GoldFactorService):
    def __init__(self, as_of: str, mode: str):
        super().__init__(FrozenMacro(as_of,mode))
        self.as_of = pd.Timestamp(as_of).to_pydatetime()

    async def analyze(self, source, window=126, as_of=None):
        return await super().analyze(source,window,as_of or self.as_of)
