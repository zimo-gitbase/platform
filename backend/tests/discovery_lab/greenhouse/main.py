from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

app = FastAPI()

@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("index.html"))

@app.get("/api/query")
def samples(hours: int = 3, sensor: str = "north"):
    """读取温室监测记录"""
    if hours < 1:
        raise HTTPException(400, "时段不足")
    if hours > 72:
        raise HTTPException(422, "超出监测窗口")
    if sensor == "offline":
        raise HTTPException(503, "传感器不可用")
    return {"state":"available","temperature":23}

@app.get("/api/cache")
def latest():
    """查看最近采样时间"""
    return {"minute":15}
