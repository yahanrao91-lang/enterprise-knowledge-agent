# RAG 知识库架构

本文描述第二阶段新增的本地 RAG 知识库：文档如何进入系统、如何切分与向量化、
检索时如何融合语义与关键词结果，以及 SQLite、Chroma 和原始文件之间的一致性边界。

> 当前阶段只实现“检索”，尚未接入大模型生成答案。检索结果是可引用的知识片段，
> 后续 Agent 阶段再把片段交给模型并调用工单工具。

## 一、总体结构

```text
                上传 / 导入
                     │
                     ▼
        ┌─────────────────────────┐
        │  KnowledgeService       │
        │  生命周期与一致性编排    │
        └───────────┬─────────────┘
                    │
        ┌───────────┼──────────────┐
        ▼           ▼              ▼
  parsers      TextChunker    EmbeddingProvider
  PDF/DOCX    600/100        BGE-small-zh-v1.5
  MD/TXT      边界优先        CPU / 懒加载
        │           │              │
        └───────────┴──────┬───────┘
                           ▼
                 ┌──────────────────┐
                 │ ChromaDB         │
                 │ PersistentClient │
                 │ cosine           │
                 └──────────────────┘

  检索请求 ──► HybridRetriever
                ├── 语义：BGE query + Chroma（Top candidate_k）
                ├── 关键词：jieba + BM25Plus（Top candidate_k）
                └── RRF 融合（k=60）──► Top-K + 引用
```

## 二、模块划分

| 模块 | 位置 | 职责 |
|---|---|---|
| 文档模型 | `models/document.py`、`models/document_chunk.py` | 文档元数据、状态、文本块 |
| 解析器 | `knowledge/parsing/` | PDF / DOCX / Markdown / TXT 转结构化文本 |
| 切分 | `knowledge/chunking.py` | 按段落、句子、标题边界切块并保留重叠 |
| 向量化 | `knowledge/embedding.py` | 本地 BGE 模型，懒加载、批处理、校验 |
| 向量库 | `knowledge/vector_store.py` | Chroma 持久化、批量 upsert、过滤、删除 |
| 关键词索引 | `knowledge/keyword_index.py` | jieba 分词与 BM25Plus |
| 混合检索 | `knowledge/retrieval.py` | 两路召回、RRF 融合、状态判定、引用 |
| 生命周期服务 | `knowledge/service.py` | 上传、去重、索引、重建、删除、统计、一致性 |
| HTTP API | `api/routes/knowledge.py` | 文档管理与检索接口 |
| 迁移 | `alembic/versions/` | 第一阶段基线 + 知识库表 |
| 导入脚本 | `scripts/import_knowledge.py` | 示例知识库幂等导入 |
| 评估脚本 | `scripts/evaluate_retrieval.py` | 真实模型检索指标 |

## 三、数据存储

| 存储 | 位置 | 内容 | 是否可重建 |
|---|---|---|---|
| SQLite | `data/app.db` | 文档元数据、文本块、状态、工单数据 | 否，事实来源 |
| 原始文件 | `data/knowledge/uploads/` | UUID 命名的上传文件 | 否，重建索引需要 |
| Chroma | `data/chroma/` | 向量、chunk 文本、过滤元数据 | 是，可从 SQLite + 文件重建 |

SQLite 是文档与 chunk 的事实来源；Chroma 是可重建的检索索引。两者之间不存在
跨存储事务，因此删除、重建和一致性检查都显式处理“部分成功”的情况。

## 四、写入流程

1. API 读取上传内容，检查扩展名、大小和空文件。
2. 计算 SHA-256。已存在相同内容时直接返回已有文档，不再写文件或向量。
3. 写入 UUID 文件名的原始文件，生成 `KB-NNNN` 文档编号，状态置为 `INDEXING`。
4. 解析文件为带标题和页码的段落集合。
5. 切分为 600 字符、100 字符重叠的文本块，保存到 `document_chunks`。
6. 批量调用本地 BGE 生成 512 维归一化向量。
7. 批量 upsert 到 Chroma，元数据包含文档编号、标题、分类、部门、chunk 序号等。
8. 状态更新为 `READY`；任何一步失败都记录 `FAILED` 和错误信息，并清理已写入的向量。

## 五、查询流程

1. 校验查询非空；空查询直接返回 `no_results`，不加载模型。
2. 给查询加 BGE 指令前缀，生成查询向量。
3. Chroma 按 `candidate_k = top_k × 3` 召回，可附加分类/部门过滤。
4. 从 SQLite 读取全部 `READY` 文档的 chunk，构建 BM25 索引并召回。
5. 按 `chunk_uid` 合并两路结果，计算 RRF 分数并按融合排名排序。
6. 返回 Top-K，附带 `semantic_rank`、`keyword_rank`、`fused_rank` 和引用编号。

## 六、一致性策略

### 删除文档

顺序为“先删除 Chroma 向量，再删除 SQLite 文档与 chunk，最后删除原始文件”。

- 向量删除失败：直接中止，文档保留，避免出现“SQLite 已删但向量仍在”的孤儿。
- 数据库删除失败：回滚数据库，并尝试用原 chunk 内容重新向量化恢复。
- 文件删除失败：数据库和向量已删除，返回 `file_deleted=false` 与警告。
- 向量恢复也失败：抛出 `ConsistencyError`，要求调用 `integrity` 并重建索引。

### 重建索引

先删除旧向量，再清空 chunk 并重新解析。解析失败会把文档标记为 `FAILED`，
不会静默保留旧文本块。

### 一致性检查

`GET /api/v1/knowledge/integrity` 返回：

- 孤儿向量：Chroma 中存在但 SQLite 中没有对应 chunk；
- 缺失向量：SQLite 有 chunk 但 Chroma 中没有；
- 原始文件缺失；
- `chunk_count` 与真实 chunk 数不一致；
- `FAILED` 文档。

接口报告问题，但不会自动修改数据。`healthy=false` 时应先排查，再对相关文档重建索引。

## 七、失败隔离

- Chroma 或模型不可用时，知识库接口返回明确的 503 错误码。
- 工单 API 不依赖 Chroma 或模型，知识库故障不影响工单创建、查询和流转。
- 健康检查保持第一阶段结构，只检查数据库，不触发模型加载或 Chroma 扫描。
- 测试全部使用 `FakeEmbeddingProvider` 与临时 Chroma，不下载模型、不污染本地数据。

## 八、配置项

| 配置 | 默认值 | 说明 |
|---|---|---|
| `EMBEDDING_MODEL_NAME` | `BAAI/bge-small-zh-v1.5` | 模型标识 |
| `EMBEDDING_MODEL_PATH` | `data/models/bge-small-zh-v1.5` | 本地权重目录 |
| `EMBEDDING_DEVICE` | `cpu` | 推理设备 |
| `EMBEDDING_DIMENSION` | `512` | 向量维度校验 |
| `CHUNK_SIZE` | `600` | 字符数 |
| `CHUNK_OVERLAP` | `100` | 重叠字符数 |
| `CHROMA_DIR` | `data/chroma` | Chroma 持久化目录 |
| `CHROMA_COLLECTION` | `enterprise_knowledge` | 集合名 |
| `SEARCH_DEFAULT_TOP_K` | `5` | 默认返回数 |
| `SEARCH_MAX_TOP_K` | `20` | 上限 |
| `SEARCH_CANDIDATE_MULTIPLIER` | `3` | 每路召回倍数 |
| `RRF_K` | `60` | RRF 平滑参数 |
| `RETRIEVAL_MIN_SIMILARITY` | `0.30` | 低置信度阈值 |

## 九、相关文档

- [document_ingestion.md](document_ingestion.md) —— 解析、切分、去重与生命周期
- [retrieval_design.md](retrieval_design.md) —— 向量、BM25、RRF 与引用
- [retrieval_evaluation.md](retrieval_evaluation.md) —— 实测指标与复现方法
- [database_migration.md](database_migration.md) —— Alembic 迁移与数据保留
- [data_model.md](data_model.md) —— 工单与知识库数据模型
