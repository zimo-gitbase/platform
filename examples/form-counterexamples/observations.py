"""Small adapter for a product's existing Python Playwright tests.

The host test provides an action, response predicate and two explicit business
projections. Neither URL, headers, DOM dump nor raw payload is written to disk.
"""
import json
from pathlib import Path


def capture(page, *, key, title, role, action, inputs, perform, matches, api_fields, ui_fields):
    """Observe one interaction performed by the caller. No assertions are derived here."""
    with page.expect_response(matches, timeout=10000) as pending:
        perform()
    response = pending.value
    api = api_fields(response.json())
    ui = ui_fields(page)
    if "http" in api:
        raise ValueError("响应码从实际请求读取")
    for fields in (inputs,api,ui):
        if not isinstance(fields,dict) or not 1 <= len(fields) <= 20:
            raise ValueError("请只选取必要的业务字段")
        for name,value in fields.items():
            if (not isinstance(name,str) or not name.strip() or len(name)>60 or "." in name
                    or type(value) not in (int,bool,str) or len(str(value))>120
                    or type(value) is int and abs(value)>9007199254740991):
                raise ValueError("字段应为简短标量")
    return {"key":key,"title":title,"steps":[
        {"role":role,"action":action,"storage":"unobserved","inputs":dict(inputs),
         "api":{"http":response.status,**api},"ui":dict(ui)}]}


def save(path, rows):
    if not 1<=len(rows)<=20 or len({row["key"] for row in rows})!=len(rows):
        raise ValueError("请提供 1 到 20 条标识互异的轨迹")
    Path(path).write_text(json.dumps({"traces":rows},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
