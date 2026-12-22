# 后端服务镜像:FastAPI + 纯标准库核心管线
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 先装依赖(独立一层,利用镜像层缓存)
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt

# 复制核心代码(核心管线为纯标准库,零额外依赖)
COPY . .

# SQLite 数据目录(compose 挂卷持久化)
RUN mkdir -p /app/data /app/logs

EXPOSE 8000

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
