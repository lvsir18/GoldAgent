"""Finite checks against successful calculation facts, not a general fact checker."""
from decimal import Decimal,InvalidOperation
import re

from ..core.arithmetic import check_numeric_equalities, printed_tolerance, NUMBER
from ..services.financial_arithmetic import FinancialArithmeticService


FACTS = {
    "unrealized_pnl":("未实现盈亏 / Unrealized PnL","CNY",("未实现盈亏","浮动盈亏","本轮浮亏","当前浮亏","浮亏","unrealized PnL")),
    "net_proceeds":("假设净回款 / Hypothetical net proceeds","CNY",("净回款","hypothetical net proceeds")),
    "net_pnl":("假设净盈亏 / Hypothetical net PnL","CNY",("假设净盈亏","hypothetical net PnL")),
    "biased_return":("同日有偏收益 / Biased same-day return","%",("有偏收益","biased return")),
    "lagged_return":("滞后收盘参考收益 / Lagged close reference return","%",("合法滞后收益","滞后参考收益","滞后收盘参考收益","lagged reference return")),
    "common_origins":("共同起点 / Common evaluation origins","count",("共同起点","common origins")),
}


def _decimal(value):
    if isinstance(value,bool) or not isinstance(value,(int,float,Decimal)):
        return None
    try:
        number=Decimal(str(value))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def calculation_facts(tool_results: list[dict]) -> list[dict]:
    facts=[]
    for observation in tool_results[-8:]:
        if observation.get('error') or not isinstance(observation.get('output'),dict):
            continue
        output=observation['output']
        name=observation.get('tool')
        if name=='calculate_financial_expression':
            expression,unit=output.get('expression'),output.get('unit')
            if (not isinstance(expression,str) or not isinstance(unit,str) or output.get('scope')!='arithmetic_only'
                or unit not in {'number','CNY','CNY/g','USD/oz','g','percent','ratio','count'}):
                continue
            try:
                verified=FinancialArithmeticService().calculate(expression,unit)
                declared=output.get('decimal_value')
                if not isinstance(declared,str) or len(declared)>128 or Decimal(declared)!=Decimal(verified['decimal_value']):
                    continue
            except (ValueError,InvalidOperation):
                continue
            # Only recomputed arithmetic enters privileged context, never provider
            # prose or the untrusted output's purported explanation steps.
            facts.append({'kind':'arithmetic','label':'算术工具结果','value':verified['decimal_value'],
                          'unit':unit,'expression':verified['expression'],'steps':verified['verified_steps']})
            continue
        result=output.get('results')
        values={}
        if name=='analyze_portfolio' and output.get('pnl_type')=='unrealized':
            values={'unrealized_pnl':output.get('pnl')}
        elif not isinstance(result,dict):
            continue
        elif name=='calculate_holding_scenarios' and not result.get('scenarios') and isinstance(result.get('current'),dict):
            current=result['current']
            values={'unrealized_pnl':current.get('unrealized_pnl'),'net_proceeds':current.get('hypothetical_net_proceeds'),'net_pnl':current.get('hypothetical_net_pnl')}
        elif name=='calculate_return_path':
            for key,path in (('biased_return','same_day_biased_return'),('lagged_return','lagged_reference_return')):
                value=_decimal(result.get(path))
                if value is not None: values[key]=value*100
        elif name=='compare_reported_model_errors':
            values={'common_origins':result.get('common_origins')}
        for key,value in values.items():
            value=_decimal(value)
            if value is not None:
                label,unit,_=FACTS[key]
                facts.append({'kind':key,'label':label,'value':str(value),'unit':unit})
    return facts


def calculation_context(tool_results: list[dict]) -> str:
    facts=calculation_facts(tool_results)
    if not facts:
        return ''
    lines=['\n【本轮已计算事实】以下来自已成功执行的确定性工具，只核对给定输入，不证明行情、共同样本或可成交性。']
    step_chars=0
    for fact in facts:
        if fact['kind']!='arithmetic':
            lines.append(f"- {fact['label']}: {fact['value']} {fact['unit']}")
            continue
        lines.append(f"- 算术工具结果（声明单位 {fact['unit']}）: {fact['expression']} = {fact['value']}")
        for step in fact['steps']:
            line=f"  已核算步骤（未推断单位）: {step['expression']} = {step['decimal_value']}"
            if step_chars+len(line)>2400:
                break
            lines.append(line)
            step_chars+=len(line)
    lines.append('正文数字与这些结果一致；不自行重算或生成未经核对的展开乘积，无法确认的公式可省略。保留各工具原有假设和来源边界。')
    return '\n'.join(lines)


def check_answer(answer: str, tool_results: list[dict]) -> dict:
    arithmetic=check_numeric_equalities(answer)
    issues=list(arithmetic['issues'])
    facts=calculation_facts(tool_results)
    checked_values=0
    for key,(_,unit,aliases) in FACTS.items():
        expected={fact['value'] for fact in facts if fact['kind']==key}
        # Conflicting calls or scenarios cannot be assigned to a prose claim safely.
        if len(expected)!=1:
            continue
        target=Decimal(next(iter(expected)))
        fenced=False
        for number,line in enumerate(answer[:40000].splitlines(),1):
            if line.lstrip().startswith(('```','~~~')):
                fenced=not fenced
                continue
            if fenced or line.lstrip().startswith('>') or re.search(r'旧费率|另一情景|如果|错误|wrong|incorrect',line,re.I):
                continue
            plain=re.sub(r'\*\*|`','',line).replace('−','-').replace('（','(').replace('）',')')
            plain=re.sub(r'(?<=[0-9]),(?=[0-9])','',plain)
            alias=next((label for label in aliases if re.search(re.escape(label),plain,re.I)),None)
            if alias is None:
                continue
            tail=re.split(re.escape(alias),plain,maxsplit=1,flags=re.I)[1]
            tail=re.sub(r'^\s*\([^)]{0,40}\)','',tail)
            match=re.match(r'^[\s:*|=：]*(?:为|是|约为|约)?\s*('+NUMBER+r')\s*(%|元|CNY|个|count)?[。；;.]?(?:\s*\|.*)?$',tail,re.I)
            if not match or (unit=='%' and match[2]!='%'):
                continue
            value=_decimal(float(match[1]))
            if value is None:
                continue
            if re.search('浮亏|亏损|loss',alias,re.I): value=-abs(value)
            checked_values+=1
            tolerance=Decimal('1e-8') if unit=='count' else max(Decimal('1e-8'),printed_tolerance(match[1]))
            if abs(value-target)>tolerance:
                issues.append({'code':'tool_value_mismatch','line':number,'fact':key})
    return {'issues':issues[:20],'equalities_checked':arithmetic['checked'],'tool_values_checked':checked_values,
            'limited':arithmetic['limited'],'scope':'bounded numeric equalities and unambiguous labeled calculation values; not complete factual or citation verification'}


def consistency_notice(language: str, draft: str) -> str:
    english=language=='en' or (language=='auto' and not re.search(r'[\u4e00-\u9fff]',draft))
    return ("The calculation explanation could not be verified within this run's budget. This research is incomplete; please narrow the request or retry."
        if english else "本次计算说明未通过一致性核对，尚未形成可用结论。请缩小问题范围后重试；已获取资料不代表完整分析。")
