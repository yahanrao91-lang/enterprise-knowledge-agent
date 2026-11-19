# 混合检索设计

本文说明语义检索、关键词检索与 RRF 融合的实现细节，包括模型输入、Chroma 查询、
BM25 分词、排名语义、置信度状态和引用格式。

## 一、为什么需要混合检索

- **语义检索**擅长处理同义表达，例如“连不上”与“连接失败”、“忘记密码”与“重置凭据”。
- **关键词检索**擅长精确术语，例如 `IRQL_NOT_LESS_OR_EQUAL`、`KB-1024`、`HDMI`、
  `No Signal`，这些词在向量空间中未必突出。
- 两路结果互补，融合后既保留语义泛化，也保留术语命中。

本阶段没有引入 LLM 重排（rerank），以避免额外模型和不可解释的分数。

## 二、语义通道

### 模型

- 模型：`BAAI/bge-small-zh-v1.5`，512 维，中文短文本检索。
- 设备：CPU（`EMBEDDING_DEVICE=cpu`）。
- 加载：首次使用时懒加载，`local_files_only=True`，只读本地 `data/models/`。
- 批处理：默认 batch size 16。
- 归一化：所有向量做 L2 归一化；零向量、NaN、Inf、维度不符都会显式报错。

### 查询指令

BGE 中文模型建议查询侧加指令前缀：

```text
为这个句子生成表示以用于检索相关文章：
```

该前缀只用于 `embed_query`，文档向量不加前缀。前缀和模型名都可通过配置覆盖。
如果更换为不需要指令的模型，应将 `EMBEDDING_QUERY_INSTRUCTION` 设为空字符串。

### 向量库

- ChromaDB `PersistentClient`，目录 `data/chroma/`。
- 集合 `enterprise_knowledge`，距离度量 `cosine`。
- 向量 ID 使用稳定的 `chunk_uid`：`doc-{document_id}-chunk-{index:04d}`。
- 元数据：`document_id`、`document_code`、`document_title`、`filename`、
  `category`、`department`、`version`、`chunk_id`、`chunk_index`、`heading`、`page_number`。
- 批量 upsert（每批 100），重复导入同一 ID 会覆盖而不是产生重复向量。
- 删除按 `document_id` 过滤，也可按 chunk ID 精确删除。

相似度由 `1 - cosine_distance` 计算并裁剪到 `[0, 1]`，仅用于展示和低置信度判断，
不参与 RRF 分数计算。

## 三、关键词通道

- 使用 jieba 的搜索模式分词，保留英文、数字和常见复合词。
- 过滤停用词、单字标点和纯空白 token。
- 索引字段为 `chunk.content + "\n" + chunk.heading`，标题中的术语也能命中。
- 使用 `rank_bm25.BM25Plus`。选择 Plus 变体的原因是小型语料上 BM25Okapi 的 IDF
  容易出现 0，导致常见词完全得不到分数；BM25Plus 对词频有更稳定的下界。
- 为避免 BM25Plus 给完全不含查询词的文档基础分，召回后要求至少一个查询 token
  出现在文档 token 中。
- 每次检索都会基于当前 `READY` 文档的 chunk 重新构建内存索引。当前数据规模
  （183 个 chunk）下构建耗时可控，但没有做增量索引或缓存。

## 四、候选召回与融合

```text
candidate_k = top_k × SEARCH_CANDIDATE_MULTIPLIER   # 默认 3
```

两路各取 `candidate_k` 个 chunk，按 `chunk_uid` 合并。融合公式：

```text
RRF_score(chunk) = Σ 1 / (RRF_K + rank_i)
```

- `RRF_K = 60`。
- `rank_i` 是该 chunk 在对应通道中的名次（从 1 开始）。
- 只在语义通道出现的 chunk 只累加语义项；只在关键词通道出现的只累加关键词项。
- 不使用原始向量相似度或 BM25 分数，避免不同量纲的分数直接相加。
- 排序键依次为：RRF 分数降序、语义排名升序、关键词排名升序、chunk_uid 字典序。
  最后的 uid 只用于保证结果稳定可复现。

## 五、返回字段

| 字段 | 含义 |
|---|---|
| `document_id` / `document_code` | 文档主键与业务编号 |
| `document_title` / `filename` | 文档标题与原始文件名 |
| `chunk_id` / `chunk_uid` | 数据库 chunk 主键与稳定 UID |
| `chunk_index` | 文档内序号，从 0 开始 |
| `heading` | 最近的 Markdown/DOCX 标题，可为空 |
| `page_number` | PDF 页码，其他格式为空 |
| `content` | 文本块原文 |
| `semantic_rank` | 语义通道名次；未命中为 null |
| `keyword_rank` | 关键词通道名次；未命中为 null |
| `fused_rank` | 融合后的最终名次 |
| `semantic_distance` / `semantic_similarity` | Chroma 距离与换算相似度 |
| `rrf_score` | 融合分数，仅用于解释排序 |
| `citation` | 引用标记，如 `[KB-1001#chunk-0003]` |

引用格式固定为 `[文档编号#chunk-四位序号]`。前端或后续 Agent 可以直接展示该标记，
用户可据此定位到文档的具体章节或页码。

## 六、置信度状态

| 状态 | 条件 | 含义 |
|---|---|---|
| `ok` | 有结果，语义通道命中，最高相似度 >= 0.30 | 正常返回 |
| `low_confidence` | 仅关键词命中，或最高相似度低于阈值 | 结果可能不相关，应提示用户 |
| `no_results` | 两路都没有结果，或查询为空 | 无可引用内容 |
| `degraded` | Chroma 查询失败，关键词通道仍工作 | 语义检索不可用，显式降级 |

`degraded` 不会伪造语义排名，`semantic_available=false`，并在 `note` 中说明原因。
嵌入模型本身不可用时不会降级为假向量，而是直接返回 503，避免“看起来能检索但结果错误”。

## 七、过滤条件

`category` 与 `department` 会同时应用于 Chroma 的 metadata filter 和 SQLite 的
关键词候选查询，保证两路候选范围一致。

它们是**业务筛选条件，不是权限边界**。当前系统没有身份认证，任何调用者都可以
通过修改参数查看其他分类或部门的知识。生产环境必须在外层增加认证与授权。

## 八、性能观察

在 28 篇文档、183 个 chunk、CPU 推理的本地环境实测：

- 首次查询约 8.9 秒，包含首次构建 BM25 索引与 jieba 初始化；
- 后续查询 P50 约 95 ms，P95 约 100 ms；
- 结果排序稳定，重复执行指标一致。

当前实现每次查询重建 BM25 索引。文档规模增长到数千 chunk 后，应改为缓存索引
或在文档变更时增量更新。

## 九、已知限制

- 未接入 rerank 模型，Top-1 仍会出现语义相近但主题不同的混淆。
- 不支持 OCR，扫描版 PDF 明确拒绝。
- 不做查询改写、同义词扩展和多轮上下文。
- BM25 索引全量构建，未做增量缓存。
- 分类/部门不是安全权限。
- 检索结果只提供原文片段，不生成自然语言答案；答案生成属于 Agent 阶段。

## 十、相关文档

- [rag_architecture.md](rag_architecture.md) —— 总体架构与存储
- [document_ingestion.md](document_ingestion.md) —— 文档解析与切分
- [retrieval_evaluation.md](retrieval_evaluation.md) —— 真实评测结果
