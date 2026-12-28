from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

app = FastAPI()

@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("index.html"))

@app.get("/api/query")
def query(role: str = "reader", size: int = 6):
    """查阅审稿清单"""
    if role != "editor":
        raise HTTPException(403, "需要编辑角色")
    if size > 24:
        raise HTTPException(422, "超过可展示条数")
    return {"state":"ready","count":size}

@app.post("/api/query")
def publish(state: str):
    """提交审稿结论"""
    if state != "draft":
        raise HTTPException(409, "非草稿")
    return {"state":"published"}
