"use client";
import { FormEvent, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { forecastApi } from "@/services/api/domain";
import { PageHeading } from "@/components/common/page-heading";
import { ResultChart } from "@/components/charts/result-chart";
import { SourceBadge } from "@/components/common/source-badge";
import { useLanguage } from "@/i18n/language";
import { userError } from "@/lib/presentation";

export default function ForecastPage() {
  const { text } = useLanguage();
  const qc = useQueryClient();
  const [horizon, setHorizon] = useState(5), [model, setModel] = useState("exponential");
  const [id, setId] = useState(""), [compare, setCompare] = useState(false);
  const catalog = useQuery({ queryKey: ["forecast-models"], queryFn: forecastApi.models });
  const history = useQuery({ queryKey: ["forecasts"], queryFn: forecastApi.list });
  useEffect(() => { if (!id && history.data?.length) setId(history.data[0].id); }, [history.data, id]);
  const result = useQuery({ queryKey: ["forecast", id], queryFn: () => forecastApi.get(id), enabled: Boolean(id) });
  const m = useMutation({
    mutationFn: () => forecastApi.create({ symbol: "AU0", horizon, model, compare }),
    onSuccess: data => { qc.setQueryData(["forecast", data.id], data); setId(data.id); qc.invalidateQueries({ queryKey: ["forecasts"] }); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); m.mutate(); };
  const data = result.data;
  const names: Record<string, string> = {
    exponential: text("指数平滑", "Exponential"), linear: text("线性趋势", "Linear"),
    ma: text("移动平均", "Moving average"), naive: text("价格不变基准", "Last-price baseline"),
    "kronos-mini": "Kronos-mini", "chronos-bolt-tiny": "Chronos-Bolt Tiny",
  };
  const modelStatus = (status?: string) => status === "available" ? text("可用", "Available")
    : status === "installed" ? text("已安装，运行时验证", "Installed; verified on use")
    : status === "disabled" ? text("未启用", "Disabled")
    : status === "dependencies_missing" ? text("待安装依赖", "Dependencies missing")
    : status === "weights_missing" ? text("待安装权重", "Weights missing") : text("状态未知", "Status unknown");
  const rows = data?.comparison?.rows ?? [];
  const warnings: Record<string, string> = {
    NO_HISTORICAL_EVALUATION: text("本次仅运行预测，尚无历史误差；可勾选模型对比进行有限窗口评估。", "Prediction only: historical errors are unknown. Select model comparison for a bounded evaluation."),
    WEEKDAY_CALENDAR_ESTIMATE: text("Kronos 的未来时间特征按工作日近似，未核对交易所节假日；T+ 表示日线步数。", "Kronos future time features approximate weekdays without exchange holidays; T+ denotes daily observations."),
    MISSING_TURNOVER_ZERO: text("缺少成交额时 Kronos 使用零值占位，未将其伪装为真实成交额。", "Kronos uses zero for missing turnover; this is not observed turnover."),
    SMALL_SAMPLE: text("对比窗口较少，历史误差和方向命中率不代表未来胜率。", "Few comparison windows: historical errors and directional accuracy do not imply future win rates."),
    PRETRAINING_OVERLAP_UNKNOWN: text("预训练数据与评估历史是否重叠未知，不能视为严格的样本外检验。", "Overlap with pretraining data is unknown; this is not a strict out-of-sample test."),
    NO_RETURN_BACKTEST: text("此处比较预测误差，尚未评估交易费用、成交与策略收益。", "This compares forecast errors; trading costs, fills and strategy returns are not evaluated."),
  };
  return <div className="space-y-4">
    <PageHeading eyebrow="MODEL ESTIMATE" title={text("黄金价格预测", "Gold Price Forecast")} description={text("基线与本地预训练模型共用行情，按相同窗口比较历史误差。历史表现不代表未来准确率。", "Baselines and local pretrained models share market data and evaluation windows. Historical performance does not imply future accuracy.")} />
    <form onSubmit={submit} className="card grid gap-4 p-5 sm:grid-cols-3">
      <label className="text-sm">{text("预测周期（日线步数）", "Horizon (daily observations)")}<input type="number" min={1} max={30} value={horizon} onChange={e => setHorizon(Number(e.target.value))} className="mt-2 w-full rounded border border-line bg-canvas p-2" /></label>
      <label className="text-sm">{text("模型", "Model")}<select value={model} onChange={e => setModel(e.target.value)} className="mt-2 w-full rounded border border-line bg-canvas p-2">{Object.entries(names).map(([value, label]) => {
        const entry = catalog.data?.find(item => item.name === value);
        const neural = value === "kronos-mini" || value === "chronos-bolt-tiny";
        return <option key={value} value={value} disabled={neural && entry?.status !== "installed"}>{label}{neural ? ` · ${modelStatus(entry?.status)}` : ""}</option>;
      })}</select></label>
      <button disabled={m.isPending} className="mt-6 rounded bg-gold p-2 font-medium text-black disabled:opacity-50">{m.isPending ? text("计算中…", "Calculating…") : text("运行预测", "Run forecast")}</button>
      <label className="flex items-center gap-2 text-sm sm:col-span-3"><input type="checkbox" checked={compare} onChange={e => setCompare(e.target.checked)} />{text("同时比较全部模型（固定历史窗口，未安装模型会明确标记）", "Compare all models (fixed historical windows; missing models are marked)")}</label>
    </form>
    <label className="block text-sm">{text("历史预测", "Forecast history")}<select value={id} onChange={e => setId(e.target.value)} className="ml-3 max-w-full rounded border border-line bg-surface p-2"><option value="">{text("选择记录", "Select a record")}</option>{history.data?.map(r => <option value={r.id} key={r.id}>{new Date(r.created_at).toLocaleString()} · {names[r.request.model] ?? r.request.model} · T+{r.request.horizon}</option>)}</select></label>
    {(m.error || result.error || history.error || catalog.error) && <p role="alert" className="text-negative">{userError(m.error || result.error || history.error || catalog.error, text)}</p>}
    {data && <>
      <section className="card p-5"><SourceBadge source={data.metadata} />
        <p className="my-3 text-xs text-muted">{text("本次结果", "Selected result")} · {names[data.request.model]} · T+{data.request.horizon} · {text("历史检验次数", "Historical evaluations")} {data.metrics.sample_count ?? "—"} · {text("起始数据条数", "Initial observations")} {data.metrics.min_train ?? "—"}</p>
        <div className="grid gap-3 sm:grid-cols-4"><Metric label={text("参考价格（元/克）", "Reference price (CNY/g)")} value={data.current_price.toFixed(2)} /><Metric label={text("平均绝对误差 MAE（元/克）", "MAE (CNY/g)")} value={data.metrics.mae?.toFixed(2) ?? "—"} /><Metric label={text("价格不变基准 MAE", "Last-price baseline MAE")} value={data.metrics.baseline_mae?.toFixed(2) ?? "—"} /><Metric label={text("历史方向命中率", "Historical directional accuracy")} value={data.metrics.direction_accuracy == null ? "—" : `${(data.metrics.direction_accuracy * 100).toFixed(1)}%`} /></div>
        <p className="mt-3 text-xs text-muted">{text("评估目标日期范围", "Evaluation target dates")}: {data.metrics.evaluation_start ?? "—"} → {data.metrics.evaluation_end ?? "—"}</p>
        <p className="mt-4 text-sm text-warning">{text("模型估计不保证未来价格；MAE/RMSE 是历史误差，不是统计置信区间。", "Model estimates are not guaranteed prices; MAE/RMSE are historical errors, not calibrated confidence intervals.")}</p>
        {(data.warnings ?? []).filter((code: string) => warnings[code]).map((code: string) => <p key={code} className="mt-2 text-xs text-muted">{warnings[code]}</p>)}
      </section>
      {rows.length > 0 && <section className="card overflow-x-auto p-5" aria-label={text("模型对比", "Model comparison")}>
        <h2 className="font-medium">{text("模型对比", "Model comparison")} · T+{data.comparison.horizon}</h2>
        {data.comparison.status === "partial" && <p className="mt-2 text-sm text-warning">{text("部分模型未完成，请查看各行状态；不能据此认定已完成全部模型对比。", "Some models did not complete. Review each row; this is a partial comparison.")}</p>}
        <p className="my-2 text-xs text-muted">{text("共同窗口数", "Common windows")}: {data.comparison.sample_count} · {text("每窗历史条数", "Context observations")}: {data.comparison.lookback} · {text("按期限末收盘价计算误差；方向不变也作为一种结果。", "Errors use the final close of each horizon; unchanged direction is a separate outcome.")}</p>
        <table className="w-full text-left text-sm"><thead><tr>{[text("模型", "Model"), text("状态", "Status"), "MAE", "RMSE", text("方向命中率", "Directional accuracy"), text("用时（毫秒）", "Elapsed (ms)")].map(label => <th key={label} className="p-2">{label}</th>)}</tr></thead><tbody>{rows.map((row: any) => <tr key={row.model} className="border-t border-line"><td className="p-2">{names[row.model]}</td><td className="p-2">{row.status === "completed" ? text("已完成", "Completed") : userError(row.error_code, text)}</td><td className="p-2">{row.metrics?.mae?.toFixed(2) ?? "—"}</td><td className="p-2">{row.metrics?.rmse?.toFixed(2) ?? "—"}</td><td className="p-2">{row.metrics?.direction_accuracy == null ? "—" : `${(row.metrics.direction_accuracy * 100).toFixed(1)}%`}</td><td className="p-2">{row.elapsed_ms}</td></tr>)}</tbody></table>
      </section>}
      <ResultChart title={text("预测路径与价格不变基准", "Forecast path vs last-price baseline")} labels={["T", ...data.predicted_prices.map((_: number, i: number) => `T+${i + 1}`)]} unit="CNY/g" series={[{ name: text("模型预测", "Forecast"), color: "#d6aa4b", values: [data.current_price, ...data.predicted_prices] }, { name: text("价格不变基准", "Last-price baseline"), color: "#a8a79f", values: Array(data.predicted_prices.length + 1).fill(data.current_price) }]} />
    </>}
  </div>;
}
function Metric({ label, value }: { label: string; value: string }) { return <div className="rounded-lg bg-canvas p-3"><div className="text-xs text-muted">{label}</div><div className="tabular mt-1 text-lg">{value}</div></div>; }
