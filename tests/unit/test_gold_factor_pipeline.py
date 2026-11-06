from datetime import datetime, timezone
import json
from io import BytesIO
from urllib.error import HTTPError
from urllib.error import URLError
import ssl

import numpy as np
import pandas as pd
import pytest

from backend.app.providers.macro.fred import FredProvider, MacroSeries, SERIES, parse_snapshot, parse_vintages
from backend.app.providers.market.sina_international import parse_history
from backend.app.services.gold_factors import align_vintages, build_features, decision_times
from backend.app.services.quant_evaluation import QuantEvaluationService, QuantProtocol, reserve_holdout
from src.errors import GoldAgentError

REAL_FIRST_VINTAGE = FredProvider._first_vintage


@pytest.fixture(autouse=True)
def synthetic_archive_boundary(monkeypatch):
    # Most provider tests isolate observations transport. Discovery has its own
    # request/coverage test below; never make a real network request in pytest.
    monkeypatch.setattr(FredProvider,"_first_vintage",lambda *args:(pd.Timestamp("1900-01-01"),b"synthetic archive directory"))


def test_archive_directory_clamps_requests_before_parsing_observations(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setattr(FredProvider,"_first_vintage",REAL_FIRST_VINTAGE)
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    requests=[]
    class Response:
        def __init__(self,payload): self.payload=payload
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size): return json.dumps(self.payload).encode()
    def get(url,**kwargs):
        args=parse_qs(urlsplit(url).query);requests.append(args)
        if urlsplit(url).path.endswith('/vintagedates'):
            assert args['sort_order']==['asc'] and args['limit']==['1']
            return Response({'count':20,'offset':0,'sort_order':'asc','vintage_dates':['2014-03-18']})
        assert args['realtime_start']==['2014-03-18']
        return Response({'count':1,'observations':[{'date':'2013-01-01','realtime_start':'2014-03-18','value':'6.2'}]})
    monkeypatch.setattr('urllib.request.urlopen',get)
    item=FredProvider()._fetch('usd_cny','2008-01-01','2015-01-01',True)
    assert len(requests)==2 and item.request_count==2
    assert item.metadata()['first_archived_vintage']=='2014-03-18'
    assert item.metadata()['unavailable_windows']==[{'start':'2008-01-01','end':'2014-03-17','reason':'BEFORE_FIRST_ARCHIVED_VINTAGE'}]
    assert item.frame.available_at.min()==pd.Timestamp('2014-03-19T12:00Z')


def vintage_series(name="real_yield"):
    records = [{"date":"2024-01-01","realtime_start":"2024-01-02","value":"2"},
               {"date":"2024-01-01","realtime_start":"2024-01-05","value":"9"},
               {"date":"2024-01-02","realtime_start":"2024-01-06","value":"."}]
    return parse_vintages(name,{"observations":records},datetime(2024,1,10,tzinfo=timezone.utc),"fixture")


def test_fred_type3_wide_columns_preserve_each_version_and_withdrawal():
    payload={"output_type":3,"count":2,"observations":[
        {"date":"2024-01-01","DFII10_20240102":"2","DFII10_20240105":"9"},
        {"date":"2024-01-02","DFII10_20240106":"."}]}
    item=parse_vintages("real_yield",payload,datetime(2024,1,10,tzinfo=timezone.utc),"synthetic")
    assert len(item.frame)==3
    values=align_vintages(pd.to_datetime(["2024-01-03T11:59Z","2024-01-03T12:00Z","2024-01-06T12:00Z","2024-01-07T12:00Z"]),item).value
    assert pd.isna(values.iloc[0]) and list(values.iloc[1:3])==[2.,9.] and pd.isna(values.iloc[-1])


@pytest.mark.parametrize("column",["DEXCHUS_20240102","DFII10_bad_date","DFII10_20240230"])
def test_invalid_or_wrong_series_vintage_columns_are_rejected(column):
    with pytest.raises(ValueError):
        parse_vintages("real_yield",{"observations":[{"date":"2024-01-01",column:"2"}]},datetime(2024,3,1,tzinfo=timezone.utc),"synthetic")


def test_fred_fetch_consumes_long_realtime_periods_without_exposing_key(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            return json.dumps({"output_type":1,"count":1,"observations":[{"date":"2024-01-01","realtime_start":"2024-01-02","realtime_end":"2024-01-10","value":"2"}]}).encode()
    def get(url,**kwargs):
        args=parse_qs(urlsplit(url).query)
        assert args["output_type"]==["1"]
        return Response()
    monkeypatch.setattr("urllib.request.urlopen",get)
    result=FredProvider()._fetch("real_yield","2024-01-01","2024-01-10",True)
    assert result.frame.value.tolist()==[2.]
    assert "CANARY" not in json.dumps(result.metadata())


def test_fred_long_history_uses_bounded_nonoverlapping_vintage_windows(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    requests=[]
    class Response:
        def __init__(self,params): self.params=params
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            stamp=self.params["realtime_start"][0].replace("-","")
            return json.dumps({"count":1,"observations":[{"date":"2015-01-01","DFII10_"+stamp:"2"}]}).encode()
    def get(url,**kwargs):
        args=parse_qs(urlsplit(url).query)
        requests.append(args)
        assert (pd.Timestamp(args["realtime_end"][0])-pd.Timestamp(args["realtime_start"][0])).days<1460
        assert args["observation_end"]==args["realtime_end"]
        return Response(args)
    monkeypatch.setattr("urllib.request.urlopen",get)
    item=FredProvider()._fetch("real_yield","2015-01-01","2026-11-06",True)
    assert len(requests)==3 and len(item.frame)==3
    assert item.metadata()["request_count"]==3
    assert requests[0]["realtime_start"]==["2015-01-01"]
    assert requests[-1]["realtime_end"]==["2026-11-06"]
    for before,after in zip(requests,requests[1:]):
        assert pd.Timestamp(after["realtime_start"][0])==pd.Timestamp(before["realtime_end"][0])+pd.Timedelta(days=1)


def test_fred_failed_later_window_does_not_return_partial_history(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            return b'{"count":1,"observations":[{"date":"2015-01-01","DFII10_20150101":"2"}]}'
    def get(url,**kwargs):
        if parse_qs(urlsplit(url).query)["realtime_start"]!=["2015-01-01"]:
            raise OSError("SECRET_CANARY_NEVER_PRINT")
        return Response()
    monkeypatch.setattr("urllib.request.urlopen",get)
    with pytest.raises(GoldAgentError) as failed:
        FredProvider()._fetch("real_yield","2015-01-01","2026-11-06",True)
    assert failed.value.code=="MACRO_DATA_UNAVAILABLE" and "CANARY" not in str(failed.value)


def test_empty_early_windows_are_not_backfilled_with_later_vintages(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    class Response:
        def __init__(self,start): self.start=start
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            if self.start=="2015-01-01": return b'{"count":0,"observations":[]}'
            return json.dumps({"count":1,"observations":[{"date":"2015-01-01","DTWEXBGS_"+self.start.replace("-",""):"100"}]}).encode()
    monkeypatch.setattr("urllib.request.urlopen",lambda url,**kwargs:Response(parse_qs(urlsplit(url).query)["realtime_start"][0]))
    item=FredProvider()._fetch("broad_dollar","2015-01-01","2026-11-06",True)
    assert item.request_count==3 and len(item.frame)==2
    assert item.frame.available_at.min()>pd.Timestamp("2018-01-01",tz="UTC")


def test_explicit_alfred_archive_gap_is_recorded_without_filling_past(monkeypatch):
    from urllib.parse import urlsplit,parse_qs
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    class Response:
        def __init__(self,start): self.start=start
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            return json.dumps({"count":1,"observations":[{"date":"2015-01-01","realtime_start":self.start,"value":"100"}]}).encode()
    def get(url,**kwargs):
        start=parse_qs(urlsplit(url).query)["realtime_start"][0]
        if start=="2015-01-01":
            body={"error_code":400,"error_message":"Bad Request.  The series does not exist in ALFRED but may exist in FRED.  Try setting realtime_start and realtime_end to today's date or removing the realtime_start and realtime_end variables."}
            raise HTTPError(url,400,"synthetic archive gap",{},BytesIO(json.dumps(body).encode()))
        return Response(start)
    monkeypatch.setattr("urllib.request.urlopen",get)
    item=FredProvider()._fetch("broad_dollar","2015-01-01","2026-11-06",True)
    assert len(item.frame)==2 and item.request_count==3
    assert item.metadata()["unavailable_windows"][0]["start"]=="2015-01-01"
    assert item.frame.available_at.min()>pd.Timestamp("2018-01-01",tz="UTC")


def test_other_http400_errors_are_not_mistaken_for_empty_archives(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    def get(url,**kwargs):
        body={"error_code":400,"error_message":"Bad Request.  The value for variable api_key is not registered."}
        raise HTTPError(url,400,"synthetic bad key",{},BytesIO(json.dumps(body).encode()))
    monkeypatch.setattr("urllib.request.urlopen",get)
    with pytest.raises(GoldAgentError) as failed:
        FredProvider()._fetch("broad_dollar","2015-01-01","2026-11-06",True)
    assert failed.value.code=="MACRO_DATA_UNAVAILABLE" and "CANARY" not in str(failed.value)


def test_transient_macro_disconnect_has_one_budgeted_retry(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,size):
            return b'{"count":1,"observations":[{"date":"2024-01-01","realtime_start":"2024-01-02","value":"2"}]}'
    def get(*args,**kwargs):
        calls.append(1)
        if len(calls)==1:raise ConnectionResetError("synthetic disconnect")
        return Response()
    monkeypatch.setattr("urllib.request.urlopen",get)
    item=FredProvider()._fetch("real_yield","2024-01-01","2024-01-10",True)
    assert len(calls)==2 and item.request_count==2 and len(item.frame)==1


def test_certificate_failure_is_not_retried_or_bypassed(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    calls=[]
    def get(*args,**kwargs):
        calls.append(1)
        raise URLError(ssl.SSLCertVerificationError("synthetic untrusted certificate"))
    monkeypatch.setattr("urllib.request.urlopen",get)
    with pytest.raises(GoldAgentError):
        FredProvider()._fetch("real_yield","2024-01-01","2024-01-10",True)
    assert len(calls)==1


def test_vintages_are_known_only_after_release_and_revisions_do_not_rewrite_past():
    item = vintage_series()
    times = pd.to_datetime(["2024-01-02T23:00Z","2024-01-03T12:00Z","2024-01-06T12:00Z","2024-01-07T12:00Z"])
    values = align_vintages(times,item).value
    assert pd.isna(values.iloc[0])
    assert list(values.iloc[1:3]) == [2.,9.]
    assert pd.isna(values.iloc[-1])  # Withdrawal is not silently replaced by an old value.
    first_only = MacroSeries(item.name,item.frame.iloc[:1],item.mode,item.retrieved_at,item.sha256)
    assert align_vintages(times[:2],first_only).value.iloc[-1] == 2


def test_latest_snapshot_never_becomes_historical_information():
    time = datetime(2024,1,10,tzinfo=timezone.utc)
    snapshot = parse_snapshot("real_yield","observation_date,DFII10\n2024-01-01,2.0\n2024-01-02,2.1\n",time,"hash")
    aligned = align_vintages(pd.to_datetime(["2024-01-03T00:00Z","2024-01-10T00:00Z"]),snapshot)
    assert pd.isna(aligned.value.iloc[0])
    assert aligned.value.iloc[1] == 2.1
    assert snapshot.mode == "snapshot_only"


def test_stale_macro_does_not_fill_indefinitely():
    assert pd.isna(align_vintages(pd.to_datetime(["2024-02-01T00:00Z"]),vintage_series()).value.iloc[0])


def test_missing_key_and_provider_errors_are_sanitized(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY",raising=False)
    with pytest.raises(GoldAgentError) as missing:
        FredProvider()._fetch("real_yield","2024-01-01","2024-01-10",True)
    assert missing.value.code == "MACRO_VINTAGES_UNAVAILABLE"
    monkeypatch.setenv("FRED_API_KEY","SECRET_CANARY_NEVER_PRINT")
    def fail(*args,**kwargs):
        raise OSError("SECRET_CANARY_NEVER_PRINT")
    monkeypatch.setattr("urllib.request.urlopen",fail)
    with pytest.raises(GoldAgentError) as failed:
        FredProvider()._fetch("real_yield","2024-01-01","2024-01-10",True)
    assert "CANARY" not in str(failed.value)


def test_independent_gold_history_is_not_a_domestic_fx_conversion():
    raw = 'callback('+json.dumps([{"date":"2024-01-01","open":"2000","high":"2020","low":"1990","close":"2010","volume":"123"}])+');'
    frame = parse_history(raw)
    assert frame.close.iloc[0] == 2010
    assert frame.volume.iloc[0] == 123
    with pytest.raises(GoldAgentError):
        parse_history("<html>unavailable</html>")
    with pytest.raises(GoldAgentError):
        parse_history(raw.replace('"2020"','"1900"'))


def test_vendor_invalid_bars_are_counted_and_not_repaired():
    rows=[{"date":date.strftime("%Y-%m-%d"),"open":2000,"high":2020,"low":1990,"close":2010,"volume":123}
          for date in pd.date_range("2024-01-01",periods=100)]
    rows[5]["high"]=1900
    frame=parse_history("callback("+json.dumps(rows)+");")
    assert len(frame)==99
    assert frame.attrs["raw_rows"]==100 and frame.attrs["dropped_rows"]==1
    assert pd.Timestamp("2024-01-06") not in frame.index


def test_legacy_fx_failure_does_not_return_estimated_gold(monkeypatch,market_frame):
    from src.data_fetcher import DataFetcher
    fetcher=DataFetcher()
    monkeypatch.setattr(fetcher,"fetch_domestic_gold",lambda **kwargs:market_frame.copy())
    def fail(**kwargs):
        raise ValueError("Synthetic FX outage")
    monkeypatch.setattr("src.data_fetcher.ak.currency_boc_sina",fail)
    with pytest.raises(ValueError,match="annual estimates"):
        fetcher.fetch_international_gold()


def experiment_fixture():
    count = 1100
    index = pd.bdate_range("2020-01-01",periods=count,tz="UTC")
    phase = np.arange(count)
    close = 500 * np.exp(np.cumsum(.0003 + .003*np.sin(phase/9)))
    frame = pd.DataFrame({"open":close*.999,"high":close*1.01,"low":close*.99,"close":close,"volume":1000},index=index)
    macro = {}
    for name in SERIES:
        value = 2 + np.sin(phase/31) if name=="real_yield" else 100 + np.sin(phase/17)
        raw = pd.DataFrame({"observation_date":index,"available_at":index+pd.Timedelta(hours=12),"vintage_date":index.date.astype(str),"value":value})
        macro[name]=MacroSeries(name,raw,"simulation",datetime(2024,5,1,tzinfo=timezone.utc),"fixture")
    return frame,macro


def test_future_price_and_vintage_perturbations_do_not_change_past_features():
    frame,macro=experiment_fixture()
    before,_=build_features(frame,macro)
    altered=frame.copy()
    altered.iloc[900:,altered.columns.get_loc("close")]*=2
    after,_=build_features(altered,macro)
    pd.testing.assert_frame_equal(before.iloc[:900],after.iloc[:900])
    assert (decision_times(frame.index)>frame.index).all()


def test_chronological_training_labels_and_final_holdout_are_separated():
    frame,macro=experiment_fixture()
    result=QuantEvaluationService().evaluate(frame,macro)
    assert result["status"]=="completed"
    for fold in result["folds"]:
        assert fold["train_end_exclusive"]-1+5<fold["validation_start"]
        assert fold["latest_fit_label_index"]<fold["test_start"]
    holdout_start=len(frame)-126
    assert all(row["origin_index"]<holdout_start for row in result["records"] if row["split"]=="development")
    assert all(row["origin_index"]>=holdout_start for row in result["records"] if row["split"]=="final_holdout")
    baseline=result["summary"]["final_holdout"]["naive"]
    assert baseline["paired_mae_difference"]==0
    assert baseline["reference_simulation"]["status"]=="reference_only"
    altered=frame.copy()
    altered.iloc[-20:,altered.columns.get_loc("close")]*=1.5
    again=QuantEvaluationService().evaluate(altered,macro)
    original=[(r["predicted_return"],r["alpha"]) for r in result["records"] if r["split"]=="development"]
    changed=[(r["predicted_return"],r["alpha"]) for r in again["records"] if r["split"]=="development"]
    assert original==changed


def test_missing_factor_model_keeps_failed_rows_instead_of_changing_cohort():
    frame,_=experiment_fixture()
    result=QuantEvaluationService().evaluate(frame,{})
    assert result["status"]=="partial"
    summary=result["summary"]["final_holdout"]
    assert summary["factor_ridge"]["requested"]==summary["price_ridge"]["requested"]
    assert summary["factor_ridge"]["return_mae"] is None
    assert summary["factor_ridge"]["failed"]==summary["factor_ridge"]["requested"]


def test_holdout_records_identical_reproductions_and_blocks_changed_or_overlapping_experiments(tmp_path):
    identity="CN:AU0:2024-01-01:2024-06-30"
    assert reserve_holdout(tmp_path,identity,"a")["status"]=="first_use"
    assert reserve_holdout(tmp_path,identity,"a")["status"]=="identical_reproduction"
    with pytest.raises(ValueError):
        reserve_holdout(tmp_path,identity,"b")
    with pytest.raises(ValueError):
        reserve_holdout(tmp_path,"CN:AU0:2024-02-01:2024-07-31","b")
    assert reserve_holdout(tmp_path,identity,"b",True)["eligible_for_confirmatory_claim"] is False


@pytest.mark.parametrize("kwargs",[{"exposure":1},{"fee_bps_per_side":float("nan")},{"alphas":(-1,)}])
def test_invalid_research_assumptions_are_rejected(kwargs):
    with pytest.raises(ValueError):
        QuantProtocol(**kwargs)
