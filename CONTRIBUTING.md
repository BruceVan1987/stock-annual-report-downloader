# 贡献指南（Contributing）

欢迎贡献！建议按以下方式进行本地开发与提交。

## 1. 开发环境
- Python >= 3.10

安装依赖（开发模式）：
```bash
pip install -e ".[dev]"
```

运行 Web：
```bash
uvicorn app.main:app --reload
```

## 2. 代码规范
使用 ruff：
```bash
ruff check .
ruff format .
```

## 3. 运行测试
```bash
pytest
```

## 4. 新增数据源/交易所适配
请优先以“可插拔 connector”的方式新增，并为 connector 增加 mock 测试，避免 CI 中真实访问外部网站。

