"""Value-free native-call diagnostics shared by the runtime and evaluation runner."""
from pydantic import BaseModel, ValidationError

ERROR_CODES = frozenset({"missing", "extra_forbidden", "float_parsing", "float_type", "int_parsing",
    "int_type", "int_from_float", "finite_number", "greater_than", "greater_than_equal", "less_than",
    "less_than_equal", "literal_error", "list_type", "dict_type", "string_type", "string_too_short",
    "string_too_long", "too_short", "too_long", "value_error", "union_tag_invalid", "union_tag_not_found",
    "model_type", "invalid_json", "invalid_value"})


def _schema_words(tool):
    """Only schema-defined words may appear as diagnostic field paths."""
    schema = tool.args_schema.model_json_schema() if tool.args_schema else {}
    words = {"$", "[item]", "[field]", "calculation", "operation"}
    def visit(value):
        if isinstance(value, dict):
            words.update(value.get("properties", {}))
            for key in ("const", "enum"):
                items=value.get(key, [])
                words.update(v for v in (items if isinstance(items,list) else [items]) if isinstance(v,str))
            for child in value.values():
                visit(child)
        elif isinstance(value,list):
            for child in value:
                visit(child)
    visit(schema)
    return words


def _field_path(location, words):
    return ".".join("[item]" if isinstance(part,int) else part if part in words else "[field]"
                    for part in location[:6]) or "$"


def argument_diagnostic(tool, arguments, *, argument_error=None):
    """No raw values, unknown field names, validation messages or exception context."""
    if argument_error or not isinstance(arguments,dict):
        return {"tool":tool.name,"stage":"json_arguments","issues":[{"field":"$",
            "code":"invalid_json" if argument_error=="invalid_json" else "dict_type"}]}
    schema=tool.args_schema
    if not isinstance(schema,type) or not issubclass(schema,BaseModel):
        return None
    try:
        schema.model_validate(arguments)
    except ValidationError as exc:
        words=_schema_words(tool)
        return {"tool":tool.name,"stage":"schema","issues":[{
            "field":_field_path(error["loc"],words),
            "code":error["type"] if error["type"] in ERROR_CODES else "invalid_value"}
            for error in exc.errors(include_input=False,include_context=False,include_url=False)[:5]]}
    return None


def response_diagnostics(response, tools):
    allowed={tool.name:tool for tool in tools}
    results=[]
    for call in response.tool_calls[:8]:
        if not isinstance(call.name,str) or call.name not in allowed:
            continue
        issue=argument_diagnostic(allowed[call.name],call.arguments,argument_error=getattr(call,"argument_error",None))
        if issue:
            results.append(issue)
    return results


def safe_diagnostics(records, tools):
    """Revalidate records at persistence boundaries, including synthetic gateways."""
    allowed={tool.name:tool for tool in tools}
    result=[]
    for record in (records[:8] if isinstance(records,list) else []):
        if not isinstance(record,dict) or not isinstance(record.get("tool"),str) or record["tool"] not in allowed or record.get("stage") not in {"json_arguments","schema"}:
            continue
        words=_schema_words(allowed[record["tool"]])
        issues=[]
        raw_issues=record.get("issues",[])
        for issue in (raw_issues[:5] if isinstance(raw_issues,list) else []):
            if not isinstance(issue,dict) or issue.get("code") not in ERROR_CODES:
                continue
            path=issue.get("field")
            if isinstance(path,str) and len(path)<=200 and all(part in words for part in path.split(".")):
                issues.append({"field":path,"code":issue["code"]})
        if issues:
            result.append({"tool":record["tool"],"stage":record["stage"],"issues":issues})
    return result
