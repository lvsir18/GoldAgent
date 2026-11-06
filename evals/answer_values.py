"""Finite value extraction for labelled answers, tables and explicit equations.

Never evaluates expressions or guesses from expected values. Ambiguous tables
fail the numeric check; human review remains necessary.
"""
import re
import unicodedata

NUMBER = r"[+\-]?[0-9]+(?:\.[0-9]+)?"
SCALAR = re.compile(r"^("+NUMBER+r")(?:\s*(?:元(?:/克)?|克|吨|%|bp|bps|个百分点|个|次|条))?$")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC",text).replace("−","-")
    text = re.sub(r"(?<=[0-9]),(?=[0-9])","",text).replace("**","").replace("`","")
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
    ratio_label = bool(re.search(r"率|比例|占比|改善|恶化|命中|相对",label))
    for index,cell in enumerate(cells[1:],1):
        cell = re.sub(r"\([^)]*\)$","",cell).strip()
        match = SCALAR.fullmatch(cell.strip())
        if not match:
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
        candidates.append((score,float(match.group(1))))
    if not candidates:
        return float("nan")
    best = max(score for score,_ in candidates)
    winners = [value for score,value in candidates if score==best]
    return winners[0] if len(winners)==1 else float("nan")


def labeled_values(pattern: str, answer: str) -> list[float] | None:
    label = _label(pattern)
    if label is None:
        return None
    values,headers = [],[]
    for line in normalize(answer).splitlines():
        if line.strip().startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r"[:\-\s]+",cell) for cell in cells):
                continue
            if not re.search(r"[0-9]",line):
                headers = cells
                continue
            if re.fullmatch(re.escape(label)+r"(?:\([^)]*\))?",cells[0]):
                values.append(_table_value(cells,headers,label))
            continue
        headers = []
        for clause in re.split(r"[；;。！？!？，]",line):
            for match in re.finditer(re.escape(label),clause):
                tail = clause[match.end():].strip()
                # Parentheses immediately after the label may contain units or
                # scenario qualifiers. Arithmetic parentheses stay with equations.
                qualifier = re.match(r"^\(([^)]{0,40})\)",tail)
                if qualifier and (re.search(r"元|克|%|bp|同日|信号|情景|滞后|未实现",qualifier.group(1))):
                    tail = tail[qualifier.end():].lstrip()
                tail = re.sub(r"^(?:为|是|约为|约)?\s*[:=]?\s*","",tail)
                first = re.match(r"^("+NUMBER+r")",tail)
                remainder = tail[first.end():].lstrip() if first else ""
                if first and not re.match(r"^[×*/+\-]",remainder):
                    values.append(float(first.group(1)))
                else:
                    results = re.findall(r"=\s*("+NUMBER+r")",tail)
                    if results:
                        values.append(float(results[-1]))
    return values
