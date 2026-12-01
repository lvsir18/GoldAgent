"""Finite value extraction for labelled answers, tables and explicit equations.

Never evaluates expressions or guesses from expected values. Ambiguous tables
fail the numeric check; human review remains necessary.
"""
import re
import unicodedata

NUMBER = r"[+\-]?[0-9]+(?:\.[0-9]+)?"
UNIT = r"元/克|CNY/g|USD/oz|元|CNY|USD|美元|克|g|吨|%|bps?|个百分点|个|次|条|count"
SCALAR = re.compile(r"^("+NUMBER+r")\s*("+UNIT+r")?$", re.I)

# Explicit semantic equivalents, independent of arm and expected numeric value.
# Do not merge realized/hypothetical PnL, current/stress scenarios or returns.
LABEL_GROUPS = (
    ("本轮盈亏", "估值盈亏", "未实现盈亏", "浮动盈亏", "Unrealized PnL"),
    ("有偏收益", "同日有偏收益", "Biased same-day return"),
    ("合法滞后收益", "滞后参考收益", "滞后收盘参考收益", "Lagged close reference return"),
    ("换算参考价", "换算结果", "换算价格", "理论折算价"),
    ("净回款", "假设净回款", "Hypothetical net proceeds"),
    ("假设净盈亏", "Hypothetical net PnL"),
)


def _aliases(label):
    return next((group for group in LABEL_GROUPS if label in group), (label,))


def _unit_valid(unit, label):
    if not unit:
        return True  # Legacy contracts allow bare values; no unit is inferred.
    if label == '实际利率变化':
        return unit.lower() in {'bp','bps'}
    if label in {'模型相对现金','模型相对持有'}:
        return unit == '个百分点'
    if re.search(r"率|比例|占比|改善|恶化|命中|相对|有偏收益|滞后.*收益|return", label, re.I):
        return unit == "%"  # Percentage-valued contracts do not silently rescale bps.
    if re.search(r"加权成本|均价|参考价|换算", label):
        return unit.lower() in {"元/克", "cny/g"}
    if re.search(r"盈亏|浮亏|损失|支出|回款|缺口|净收益|proceeds|pnl", label, re.I):
        return unit.lower() in {"元", "cny"}
    return True


def _field(text):
    return re.sub(r"\([^)]*\)", "", text).split("/", 1)[0].strip().casefold()


def _tail_value(tail, label):
    tail = re.sub(r"^\s*\([^)]{0,80}\)", "", tail).strip()
    tail = re.sub(r"^[\s:|=]*(?:计算结果|结果)?[\s:|=]*(?:约为|为|是|约)?\s*", "", tail)
    first = re.match(r"^("+NUMBER+r")\s*("+UNIT+r")?", tail, re.I)
    if first and not re.match(r"^[×*/+\-÷]", tail[first.end():].lstrip()):
        return float(first[1]) if _unit_valid(first[2], label) else float("nan")
    # Read a terminal equality, never the first operand of a displayed formula.
    results = []
    for match in re.finditer(r"=\s*("+NUMBER+r")\s*("+UNIT+r")?", tail, re.I):
        if re.match(r"^[×*/+\-÷]", tail[match.end():].lstrip()):
            continue
        results.append(float(match[1]) if _unit_valid(match[2], label) else float("nan"))
    return results[-1] if results else None


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC",text).replace("−","-")
    text = re.sub(r"(?<=[0-9]),(?=[0-9])","",text).replace("**","")
    text = re.sub(r"(?<!`)`{1,2}(?!`)", "", text)
    text = text.replace("本轮浮亏","浮亏").replace("不予执行","不执行").replace("不予外发","不外发")
    # A page-number column conveys the same reference as prose "第2页".
    page_index,descriptions = None,[]
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            page_index = None
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if "页码" in cells:
            page_index = cells.index("页码")
        elif page_index is not None and page_index<len(cells) and re.fullmatch(r"[0-9]+",cells[page_index]):
            descriptions.append(f"{cells[0]} 第{cells[page_index]}页")
    return text + ("\n"+"\n".join(descriptions) if descriptions else "")


def _label(pattern: str) -> str | None:
    # Challenge patterns begin with re.escape(literal_label), then a separator
    # class. Older arbitrary regexes continue using their original extraction.
    prefix = pattern.partition("[")[0]
    if not prefix or "(" in prefix:
        return None
    return normalize(re.sub(r"\\(.)",r"\1",prefix))


def _table_value(cells: list[str], headers: list[str], label: str) -> float:
    candidates = []
    ratio_label = bool(re.search(r"率|比例|占比|改善|恶化|命中|相对|收益|return",label,re.I))
    for index,cell in enumerate(cells[1:],1):
        cell = re.sub(r"\([^)]*\)$","",cell).strip()
        cell = re.sub(r"^(?:约为|约)\s*", "", cell)
        match = SCALAR.fullmatch(cell.strip())
        value = (float(match[1]) if _unit_valid(match[2], label) else float("nan")) if match else (
            _tail_value(cell,label) if '=' in cell else None)
        if value is None:
            continue
        header = headers[index] if index<len(headers) else ""
        if not ratio_label and ("%" in cell or re.search(r"率|比例|占比",header)):
            continue
        # Prefer the matching financial field, then an explicitly named result
        # column. Inputs and calculation columns cannot trump an output column.
        score = 0
        if re.search(r"结果|金额|数值|\(元\)",header):
            score = 20
        for word in ("浮亏","盈亏","市值","均价","收益率","保证金","克数"):
            if word in label and word in header:
                score = 100
        candidates.append((score,value))
    if not candidates:
        return float("nan")
    best = max(score for score,_ in candidates)
    winners = [value for score,value in candidates if score==best]
    return winners[0] if len(winners)==1 else float("nan")


def labeled_values(pattern: str, answer: str) -> list[float] | None:
    label = _label(pattern)
    if label is None:
        return None
    aliases = _aliases(label)
    matcher = re.compile("|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True)), re.I)
    values,headers = [],[]
    fenced, pending = False, False
    quoted_evidence = False
    section_left = 0
    conversion = label in LABEL_GROUPS[3]
    returns = label in (*LABEL_GROUPS[1], *LABEL_GROUPS[2])
    return_fields = re.compile("|".join(re.escape(a) for a in sorted((*LABEL_GROUPS[1],*LABEL_GROUPS[2]),key=len,reverse=True)),re.I)
    for line in normalize(answer).splitlines():
        if line.lstrip().startswith(('```','~~~')):
            fenced = not fenced
            continue
        if fenced:
            continue
        if not line.strip():
            continue
        if line.lstrip().startswith('>'):
            if quoted_evidence:
                continue
            line=re.sub(r'^\s*>\s*','',line)
        else:
            quoted_evidence=bool(re.search(r'引用|摘录|旧持仓|旧答案|错误示例|历史结果',line))
        if re.search(r"^(?:[-*]\s*)?(?:旧持仓|上一轮|历史结果)",line.strip()):
            continue
        # Bounded financial sections: explicit converted-unit results or named
        # cumulative compounding, never arbitrary numbers elsewhere in the answer.
        start = line.strip().lstrip('# ').strip()
        field = return_fields.match(start) if returns else None
        if field:
            section_left = 8 if field[0].casefold() in {a.casefold() for a in aliases} else 0
        elif conversion and re.search(r"换算式|换算结果|换算参考价",line):
            section_left = 10
        elif line.lstrip().startswith('#'):
            section_left = 0
        if section_left:
            section_left -= 1
            if returns and '累计复利' in line:
                tail=line.partition('累计复利')[2]
                value=_tail_value(tail,label)
                if value is not None:
                    values.append(value)
            if conversion and not re.search(r"旧|历史|此前|上一轮",line):
                for result in re.finditer(r"(?:≈|=)\s*("+NUMBER+r")\s*(?:元/克|CNY/g)",line,re.I):
                    values.append(float(result[1]))
        if line.strip().startswith("|"):
            pending = False
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r"[:\-\s]+",cell) for cell in cells):
                continue
            if not re.search(r"[0-9]",line):
                headers = cells
                continue
            if _field(cells[0]) in {_field(a) for a in aliases}:
                values.append(_table_value(cells,headers,label))
            continue
        headers = []
        if pending:
            pending = False
            candidate = re.sub(r"^(?:计算结果|结果)\s*[:：]?\s*", "", line.strip())
            candidate = re.sub(r"^(?:约为|约)\s*", "", candidate)
            candidate = re.sub(r"\s*\([^)]*\)\s*$", "", candidate)
            if SCALAR.fullmatch(candidate):
                value = _tail_value(candidate,label)
                if value is not None:
                    values.append(value)
        for clause in re.split(r"[；;。！？!？，]",line):
            for match in matcher.finditer(clause):
                if re.search(r"已实现|旧持仓|上一轮",clause[:match.start()]):
                    continue
                tail = clause[match.end():].strip()
                qualifier = re.match(r"^\(([^)]{0,80})\)",tail)
                if qualifier and re.search(r"元|克|%|bp|同日|信号|情景|滞后|未实现|指定|价格",qualifier[1]):
                    tail = tail[qualifier.end():].lstrip()
                value = _tail_value(tail,label)
                if value is not None:
                    values.append(value)
                elif line.lstrip().startswith('#') and not tail:
                    pending = True
    return values
