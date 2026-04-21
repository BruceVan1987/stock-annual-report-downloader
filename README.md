# A股财报自动下载与本地检索（SSE/SZSE）

一个本地运行的小系统：从上交所/深交所官网发现并下载指定公司在指定年度（默认 2024/2025）的年报/半年报 PDF，按“公司/年度/类型”落地分类；并将元数据写入 SQLite、对 PDF 抽取文本建立全文索引，提供本地 Web 检索与预览。

新增能力：
- 支持 **申万一级行业** 板块列表（AkShare）
- 支持按板块选择 **“市值前三龙头”** 并一键下载其财报（过滤 ST/退市等）

## 1. 安装
进入项目目录后执行：

```bash
pip install -r requirements.txt
```

## 2. 运行
启动 Web：

```bash
uvicorn stock_annual_report_downloader.main:app --reload
```

浏览器打开：`http://127.0.0.1:8000/`

## 3. 样本同步（2+2 公司）
在页面点击「同步样本财报（后台任务）」。

也可以调用（旧接口，阻塞直到完成）：

```bash
curl -X POST http://127.0.0.1:8000/api/tasks/sync
```

推荐使用任务接口（可追踪进度/日志）：
```bash
curl -X POST http://127.0.0.1:8000/api/tasks -H 'Content-Type: application/json' -d '{"type":"sync_sample","params":{}}'
```

下载与索引数据默认写入：
- `data/`（PDF 与抽取文本）
- `var/`（SQLite 与 Whoosh 索引）

## 4. 按申万板块下载“龙头财报”
页面中选择「申万一级行业」板块后：
1) 点击「查看龙头」预览该板块“市值前三”龙头股  
2) 点击「下载该板块龙头财报（后台任务）」触发下载与索引

也可以直接调用接口：
```bash
curl "http://127.0.0.1:8000/api/sw/sectors/first"
curl "http://127.0.0.1:8000/api/sw/sectors/first/801010.SI/leaders?top_n=3&refresh=1"
curl -X POST http://127.0.0.1:8000/api/tasks -H 'Content-Type: application/json' \
  -d '{"type":"sync_sw_sector_first","params":{"sector_code":"801010.SI","top_n":3,"years":[2024,2025],"periods":["annual","semiannual"]}}'
```

如需一次性扫描并缓存“全部板块”的龙头（避免逐个板块首次打开时较慢），可创建刷新任务：
```bash
curl -X POST http://127.0.0.1:8000/api/tasks -H 'Content-Type: application/json' \
  -d '{"type":"refresh_sw_leaders_first","params":{"top_n":3}}'
```

## 5. 配置
默认样本公司与年份范围在 `src/stock_annual_report_downloader/settings.py` 中，可按需调整。

## 6. 开发与质量
```bash
pip install -e ".[dev]"
ruff format .
ruff check .
pytest
```

## 7. 免责声明
本工具仅用于学习与个人研究，请遵守交易所网站的使用条款与 robots/访问频率限制。
