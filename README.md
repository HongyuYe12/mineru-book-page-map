# Evidence-Grounded Visual AI Paper Assistant

面向 CV、深度估计和视觉 AI 论文的可验证检索与问答系统。它不是通用“上传 PDF 聊天”：回答必须附带论文原文和 PDF 物理页码，证据不足时拒绝作答。

原有的 MinerU PDF 转 Markdown 与页码映射命令仍然保留；系统服务在这一解析层之上增加文档分块、混合检索、重排、引用问答、反馈和评测。

## 数据流

```text
PDF 批量上传
  -> MinerU OCR 与版面解析
  -> Markdown + PDF 页码映射（自动验收）
  -> 按章节、段落和页码分块
  -> PostgreSQL 元数据 + Qdrant 向量增量索引
  -> BM25 / 向量 / RRF 混合检索
  -> Cross-Encoder 重排
  -> 答案 + PDF 页码 + 原文引用 + 置信度 / 拒答
```

Redis 保存异步解析队列和检索缓存。API 与 Worker 输出结构化 JSON 日志，包括检索方式、延迟、引用数量和错误。

## Docker Compose 启动

需要 Docker Desktop。第一次构建会安装 MinerU、PyTorch 和模型相关依赖，镜像较大；第一次检索还会下载 embedding 和 reranker 模型。

```powershell
cd C:\Users\hongy\Desktop\MinerU\mineru-book-tool
Copy-Item .env.example .env
docker compose up --build -d
docker compose ps
```

启动后：

- Web 界面：<http://localhost:8501>
- API 文档：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>

查看解析进度和错误：

```powershell
docker compose logs -f worker
docker compose logs -f api
```

停止服务但保留论文和索引：

```powershell
docker compose down
```

只有明确要删除数据库、论文和索引时才运行 `docker compose down -v`。

## 问答模型

未配置 LLM 时，系统仍可完成 OCR、混合检索、重排、拒答和页码引用，并返回最相关原文。要生成归纳答案，可在 `.env` 中配置任意 OpenAI-compatible 接口：

```dotenv
EVIDENCE_LLM_BASE_URL=http://host.docker.internal:11434/v1
EVIDENCE_LLM_API_KEY=
EVIDENCE_LLM_MODEL=qwen2.5:7b
```

生成器只能引用检索结果中的 `[S1]`、`[S2]` 等证据；服务会丢弃不存在的引用。页码来自 MinerU 内容块与 Markdown 的映射，不由 LLM 猜测。

## API

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| `POST` | `/v1/documents` | 批量上传 PDF；相同 SHA-256 不重复入库 |
| `GET` | `/v1/documents` | 查看论文和解析状态 |
| `GET` | `/v1/jobs/{job_id}` | 查看异步任务阶段和进度 |
| `POST` | `/v1/search` | BM25、向量或混合检索，可选重排 |
| `POST` | `/v1/answer` | 带引用、置信度和拒答结果的问答 |
| `POST` | `/v1/feedback` | 保存有用/无用反馈和检索轨迹 |

示例：

```powershell
$body = @{
  query = "What does the scale-invariant loss improve?"
  mode = "hybrid"
  rerank = $true
  limit = 8
  document_ids = @()
} | ConvertTo-Json

Invoke-RestMethod http://localhost:8000/v1/answer `
  -Method Post -ContentType "application/json" -Body $body
```

## 系统评测

评测集使用 JSONL，每题必须人工标注：类别、是否可回答、论文标题和正确 PDF 页码。模板见 `eval/questions.example.jsonl`。正式结果不能使用模板占位符；应从实际收录论文构建 100–200 题，覆盖方法、数据集、实验、消融、跨段落和无答案问题。

```powershell
.\.venv\Scripts\python.exe -m evidence_ai.evaluation `
  .\eval\questions.jsonl -o .\eval\results.json
```

命令会对比四种配置并输出 `Recall@5`、`MRR`、引用正确率、拒答准确率和 P95 延迟：仅向量、仅 BM25、混合检索、混合检索加重排。

## 独立 PDF 转换工具

不启动整套服务时，仍可只使用原来的本地转换器：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1
.\run.ps1 -Pdf "D:\papers\paper.pdf" -OutputDir "D:\papers\paper-output"
```

搜索、验收和从 MinerU 原始结果重建：

```powershell
.\.venv\Scripts\python.exe .\mineru_book.py search .\paper-output "关键词"
.\.venv\Scripts\python.exe .\mineru_book.py verify .\paper-output
.\.venv\Scripts\python.exe .\mineru_book.py rebuild .\paper.pdf -o .\paper-output
```

最终输出包含 Markdown、页码映射 JSON/Markdown、图片、MinerU 原始结果和日志。`verify` 要求页码匹配率为 100%、Markdown 图片丢失数为 0。

## 本地测试

旧的 `.venv` 只含 MinerU 依赖时，先安装服务依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-api.txt
$env:PYTHONPATH=(Get-Location).Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

GitHub Actions 会在每次 push 和 pull request 时运行单元测试。
