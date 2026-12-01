"""Public, bilingual failure reasons; no provider text or internal identifiers."""
import re


def research_failure_notice(issue: str, phase: str, language: str, question: str, tool_results: list[dict], *, repair_attempted: bool = False) -> str:
    english = language == "en" or (language == "auto" and not re.search(r"[\u4e00-\u9fff]", question))
    final = phase in {"synthesize", "quick_synthesize"}
    if issue == "portfolio_evidence_missing":
        zh = "缺少当前参考价或经工具核验的持仓计算结果，无法完成盈亏测算"
        en = "a current reference price or verified holding calculation is missing"
    elif issue in {"truncated_synthesis", "truncated_plan_or_calls"}:
        zh = "最终回答未能在生成预算内完成" if final else "资料查询步骤的生成被截断"
        en = "the final answer exceeded its generation budget" if final else "the evidence-request generation was truncated"
    elif issue in {"textual_tool_protocol", "tools_during_synthesis", "invalid_planning_control"}:
        zh = ("最终回答格式异常" if final else "资料查询步骤格式异常") + ("，纠正后仍未完成" if repair_attempted else "，尚未完成")
        en = ("the final answer had an invalid format" if final else "the evidence-request format was invalid") + (" after correction" if repair_attempted else "")
    elif issue == "invalid_tool_arguments":
        zh, en = "资料查询参数未通过校验", "the evidence-request parameters were invalid"
        if repair_attempted:
            zh += "，纠正后仍不可用"
            en += " after correction"
    elif issue == "empty_response":
        zh, en = "模型未返回可用回答", "the model did not return a usable answer"
    else:
        zh, en = "模型响应未通过本阶段校验", "the model response did not pass this stage's checks"
    count = sum(not result.get("error") for result in tool_results)
    if english:
        obtained = f" {count} evidence queries or calculations succeeded, but they do not constitute a complete analysis." if count else " No usable conclusion was produced."
        return f"Research incomplete: {en}.{obtained} You can review the available evidence and retry."
    obtained = f"已完成 {count} 项资料查询或计算，但这些资料不代表完整分析。" if count else "尚未形成可用结论。"
    return f"本次研究未能正确完成：{zh}。{obtained}可查看本次已获取的资料与来源后重试。"
