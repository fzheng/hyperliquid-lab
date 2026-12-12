FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py hl_client.py strategies.py risk.py main.py data_collector.py backtest.py ./

# 运行时配置全部来自环境变量（docker-compose 的 env_file），不要把 .env 烘进镜像
CMD ["python", "main.py"]
