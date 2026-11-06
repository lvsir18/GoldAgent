"use client";
import { useQuery } from "@tanstack/react-query";
import { apiClient } from "@/services/api/client";
import { useLanguage } from "@/i18n/language";

type Factor = {name:string;status:string;value:number|null;observation_date?:string|null;available_at?:string|null;metadata?:{availability_mode:string;unit:string}|null};
type FactorResult = {status:string;as_of:string;factors:Factor[];historical_associations:{factor:string;correlation:number|null;sample_count:number}[];warnings:string[]};

export function GoldFactorPanel() {
  const { text } = useLanguage();
  const query = useQuery({queryKey:["gold-factors"],queryFn:()=>apiClient<FactorResult>("/market/factors"),retry:false,staleTime:60000});
  const labels: Record<string,string> = {real_yield:text("美国十年期实际利率参考", "US 10-year real-yield reference"),broad_dollar:text("广义美元指数（非 ICE DXY）", "Broad US dollar index (not ICE DXY)"),usd_cny:text("美元兑人民币参考", "USD/CNY reference"),real_yield_change_5d:text("实际利率五步变化", "Real-yield five-step change"),broad_dollar_change_5d:text("美元指数五步变化", "Dollar five-step change"),usd_cny_change_5d:text("人民币汇率五步变化", "USD/CNY five-step change")};
  const refs: Record<string,string> = {real_yield:"DFII10",broad_dollar:"DTWEXBGS",usd_cny:"DEXCHUS"};
  const data = query.data && Array.isArray(query.data.factors) ? query.data : null;
  return <section className="card mt-4 space-y-3 p-5" aria-label={text("黄金宏观因子", "Gold macro factors")}>
    <h2 className="font-medium">{text("黄金宏观因子", "Gold macro factors")}</h2>
    <p className="text-xs text-muted">{text("区分观测日期与可用时间；历史相关关系不代表因果、预测准确率或交易信号。", "Observation dates and availability differ. Historical association does not establish causation, forecast accuracy or a trading signal.")}</p>
    {query.isPending && <p role="status" className="text-sm text-muted">{text("正在获取因子资料…", "Loading factor data…")}</p>}
    {(query.isError || (!query.isPending && !data)) && <p role="status" className="text-sm text-warning">{text("因子资料暂不可用；技术分析仍可查看，请稍后重试。", "Factor data is unavailable. Technical analysis remains available; retry later.")}</p>}
    {data && <>
      {data.status !== "completed" && <p className="text-sm text-warning">{text("资料或历史版本不完整，尚不能给出完整的历史因子分析。", "Data or historical vintages are incomplete; a full historical factor analysis is unavailable.")}</p>}
      <div className="grid gap-3 md:grid-cols-3">{data.factors.map(factor => <div key={factor.name} className="rounded-lg bg-canvas p-3">
        <p className="text-xs text-muted">{labels[factor.name]}</p>
        <p className="tabular my-2 text-xl">{factor.status === "available" && factor.value != null ? `${factor.value.toFixed(factor.name === "usd_cny"?4:2)} ${factor.metadata?.unit ?? ""}` : text("暂无资料", "Unavailable")}</p>
        <p className="text-xs text-muted">{text("观测日期", "Observation date")}: {factor.observation_date?.slice(0,10) ?? "—"}</p>
        <p className="break-words text-xs text-muted">{text("可用时间", "Available at")}: {factor.available_at ? new Date(factor.available_at).toLocaleString() : "—"}</p>
        {factor.metadata?.availability_mode === "snapshot_only" && <p className="mt-2 text-xs text-warning">{text("仅当前快照，不能用于证明历史时点已知。", "Current snapshot only; historical availability is unverified.")}</p>}
        {factor.metadata?.availability_mode === "alfred_conservative_date" && <p className="mt-2 text-xs text-muted">{text("使用历史版本，并按保守时间延后可用。", "Historical vintages with conservatively delayed availability.")}</p>}
        {refs[factor.name] && <a className="mt-2 inline-block text-xs text-gold underline" href={`https://fred.stlouisfed.org/series/${refs[factor.name]}`} target="_blank" rel="noopener noreferrer">FRED · {refs[factor.name]}</a>}
      </div>)}</div>
      {data.historical_associations.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr><th className="p-2">{text("因子", "Factor")}</th><th className="p-2">{text("与后续五步收益的历史相关系数", "Historical correlation with subsequent five-step returns")}</th><th className="p-2">{text("样本数", "Samples")}</th></tr></thead><tbody>{data.historical_associations.map(row => <tr key={row.factor}><td className="p-2">{labels[row.factor]}</td><td className="p-2">{row.correlation?.toFixed(3) ?? "—"}</td><td className="p-2">{row.sample_count}</td></tr>)}</tbody></table></div>}
      <p className="text-xs text-muted">{text("尚无本次分析的样本外预测或收益结论。", "This analysis provides no out-of-sample forecasting or return conclusion.")}</p>
    </>}
  </section>;
}
