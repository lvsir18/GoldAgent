"""Bounded verification of displayed numeric equalities; never executes code."""
import ast
from decimal import Decimal, DecimalException, localcontext
import re

NUMBER = r"[+\-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+\-]?[0-9]{1,3})?"
EQUALITY = re.compile(r"(?<![0-9.eE])(?P<left>[0-9(\-+][0-9.eE \t()+*/%\-]{2,239})=\s*(?P<right>[0-9(\-+][0-9.eE \t()+*/%\-]{0,239})(?![0-9.eE])")


def printed_tolerance(literal: str) -> Decimal:
    parts=literal.lower().split('e')
    places=len(parts[0].partition('.')[2])
    exponent=int(parts[1]) if len(parts)==2 else 0
    return Decimal(1).scaleb(exponent-places)/2


def numeric_expression(expression: str) -> Decimal | None:
    """Only decimal literals, parentheses and + - * /, with strict work limits."""
    if len(expression)>240 or not re.fullmatch(r"[0-9.eE \t()+*/%\-]+",expression):
        return None
    expression=re.sub(r"([0-9]+(?:\.[0-9]+)?)\s*%",r"(\1/100)",expression.strip())
    try:
        tree=ast.parse(expression,mode="eval")
        nodes=list(ast.walk(tree))
        if len(nodes)>100:
            return None
        def visit(node,depth=0):
            if depth>10:
                raise ValueError
            if isinstance(node,ast.Constant) and type(node.value) in {int,float}:
                literal=ast.get_source_segment(expression,node)
                if len(literal)>32:
                    raise ValueError
                value=Decimal(literal)
            elif isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
                value=visit(node.operand,depth+1)*(1 if isinstance(node.op,ast.UAdd) else -1)
            elif isinstance(node,ast.BinOp) and isinstance(node.op,(ast.Add,ast.Sub,ast.Mult,ast.Div)):
                left,right=visit(node.left,depth+1),visit(node.right,depth+1)
                if isinstance(node.op,ast.Add): value=left+right
                elif isinstance(node.op,ast.Sub): value=left-right
                elif isinstance(node.op,ast.Mult): value=left*right
                else: value=left/right
            else:
                raise ValueError
            if not value.is_finite() or abs(value)>Decimal('1e100'):
                raise ValueError
            return value
        with localcontext() as context:
            context.prec=40
            context.Emax=200
            context.Emin=-200
            return visit(tree.body)
    except (ValueError,SyntaxError,DecimalException,RecursionError,OverflowError):
        return None


def check_numeric_equalities(answer: str) -> dict:
    issues=[]
    checked=0
    fenced=False
    for line_number,line in enumerate(answer[:40000].splitlines(),1):
        if line.lstrip().startswith(('```','~~~')):
            fenced=not fenced
            continue
        if fenced or line.lstrip().startswith('>') or len(line)>2000:
            continue
        if re.search(r"错式|错误(?:示例|公式|算式)|不成立|incorrect|wrong|not\s+equal",line,re.I):
            continue
        line=re.sub(r"https?://\S+","",line)
        # A Markdown bullet is not a unary minus; signed literals remain intact.
        line=re.sub(r"^\s*[-+*]\s+", "", line)
        line=re.sub(r"\*\*(.+?)\*\*",r"\1",line).replace('`','')
        line=line.translate(str.maketrans({'×':'*','÷':'/','−':'-','＋':'+','＝':'=','（':'(','）':')','％':'%'}))
        line=re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?:\D|$))","",line)
        line=re.sub(r"(?<=[0-9])(?:…|\.{3})\s*(?=%)", "", line)
        cursor=0
        while (match:=EQUALITY.search(line,cursor)) is not None:
            end=match.end()
            cursor=match.start('right') if line[end:].lstrip().startswith('=') else end
            cursor=max(cursor,match.start()+1)
            if checked>=32:
                return {"checked":checked,"issues":issues,"limited":True}
            left=match['left'].strip()
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",left) or not re.search(r"[0-9].*[+*/\-].*[0-9]",left):
                continue
            actual=numeric_expression(left)
            right=match['right'].strip()
            expected=numeric_expression(right)
            if actual is None or expected is None:
                continue
            scalar=re.fullmatch('('+NUMBER+r')\s*(%?)',right)
            tolerance=Decimal('1e-8')
            if scalar:
                tolerance=printed_tolerance(scalar[1])
                if scalar[2]: tolerance/=100
            checked+=1
            if abs(actual-expected)>max(Decimal('1e-8'),tolerance):
                issues.append({"code":"numeric_equality_mismatch","line":line_number})
    return {"checked":checked,"issues":issues,"limited":False}
