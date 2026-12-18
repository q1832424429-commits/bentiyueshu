# 工业本体基础规范与数据模型

后续编码、阶段验收和交付遵循 [项目开发文档](docs/development.md)。

本模块从 V1.0 修订版 Word 规范转录七要素定义、字段及分类边界，以 Pydantic 提供公共数据模型和超边结构。使用 Python 3.11 或以上版本。

## 配置与字段口径

| 文件 | 内容 |
| --- | --- |
| [七要素规范](config/seven_elements.yaml) | 七要素的原文定义、字段名称、中文含义、M/C/O 等级、字段解释、示例、公共字段与子结构。56 个字段包含 35 个 M、20 个 C、1 个 O。 |
| [语义边界](config/semantic_boundaries.yaml) | 七类划分边界、10 组交叉要素处理原则、分类判定问题。 |
| [超边规范](config/hyperedge_spec.yaml) | 适用原则、普通二元关联的处理方式，以及类型级和实例级字段。 |

Word 规范的 `source` 要求通过 `Evidence` 表达。文档证据填写 `document` 和 `locator`，数据证据填写可识别的 `data_source`，`origin` 明确区分原文陈述与归纳。超边的 `hyperedge_id` 或 `type_id` 承担相应记录的标识职责。公共限定字段通过模型继承复用。

## 模型与接口

- `schemas.common` 提供 `Evidence`、`Value`、`Condition`、`ConditionGroup`、`KnowledgeReference`、`CommonQualifiers` 及校验辅助结构。节点引用序列化为字符串 ID。条件字面值使用 `Value` 对象，条件中的字符串比较值表示知识节点引用。显式无条件用字符串 `"TRUE"`，明确未知用 `{"status": "unknown"}`，尚无法形式化的条件用 `{"status": "pending_formalization", "text": "..."}`。省略可选值表示未提供。
- `schemas.hyperedge` 提供 `HyperedgeType` 和 `Hyperedge`。参数可使用已有属性记录的 `attribute_ref`，或提供内联 `value` 和 `datatype`。参数省略 `owner_role` 时归属于整体关联。同一角色有多个节点时，使用 `owner_node_ref` 消除歧义。角色基数的 `"unbounded"` 表示已知无上限。
- `KnowledgeRegistry` 可独立提供 `concepts`（概念 ID → 七要素类别）和 `nodes`（节点 ID → 概念 ID）。传入的映射用于验证相应引用。空映射表示无注册项，省略映射表示该层级未提供。
- `SpecificationLoader` 默认从项目的 `config/` 读取，也接受显式配置目录。三个 `load_*` 方法返回经过校验的配置对象。`get_element_fields()` 返回实例级字段定义。`get_common_json_schemas()` 和 `get_hyperedge_json_schemas()` 返回可序列化的结构 Schema。`build_recognition_context()` 返回概念识别上下文，包括分类依据、冲突处理、超边适用原则及证据要求。
- 实例引用检查通过 `Hyperedge.model_validate(payload, context={"registry": registry, "hyperedge_type": edge_type})` 启用。类型定义可通过 `HyperedgeType.model_validate(payload, context={"registry": registry})` 校验专业概念引用。关联角色校验需要类型定义，节点查验需要节点注册表。跨字段、注册表和审核门控检查由 Python 执行。

## 测试

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

通过环境变量 `ONTOLOGY_SPEC_DOCX` 指定原始 Word 文件的路径，会额外逐项对照原文段落和表格。测试中的汽车热管理、机械加工和装配检测数据是合成验证样例。

## 未决口径

- 原规范未把 M/C/O 的适用条件逐条形式化。例如事件时间在何种场景必填，概念层定义怎样满足实例的 M 级要求。配置保留原文。
- 原规范同时允许关系端点引用合法知识节点、使用 `source_entity` 与 `target_entity` 作为字段名。事件与行动既可共享标识也可建立引用。端点范围和复用策略仍需后续建模明确。
- 量值范围、公差及专业单位缺少统一的结构和词表，公共模型保留结构化原值。类型可记录参数、条件及业务限制的定义，当前只在类型和角色均审核确认时执行明确的角色基数和允许概念类型校验。任意专业限制、业务语义是否重复、跨记录 ID 唯一性由后续模块判断。

## 第二步 文档预处理

```python
from document.chunker import ChunkConfig
from document.pipeline import process_document

result = process_document(
    "工业规范.docx",
    user_scope=None,
    output_root="outputs",
    chunk_config=ChunkConfig(target_tokens=3000),
)
entry = result.evidence_index.lookup(result.chunks[0].block_refs[0])
print(entry.source.locator, entry.original_text)
```

输入支持 DOCX、文本型 PDF、TXT 和 Markdown。输出目录为 `<output_root>/<document_id>/<run_id>/`，每次成功运行发布五份 JSON。按原始文件名和内容计算文档 ID，同一文档可保留多次运行结果。输出中的 `domain_profile.json` 直接符合 `DomainProfile`，模型来源和可用 Token 统计记录在报告中。

默认使用 OpenAI 兼容接口。设置 `ONTOLOGY_LLM_MODEL`、`ONTOLOGY_LLM_BASE_URL`（例如供应商的 `/v1` 接口根地址）和 `ONTOLOGY_LLM_API_KEY`。可选设置 `ONTOLOGY_LLM_TIMEOUT`、`ONTOLOGY_LLM_RETRIES` 和 `ONTOLOGY_LLM_JSON_MODE`（设为 `0` 时由提示及本地校验处理 JSON）。可传入其他 `LLMClient` 实现。测试注入 `MockLLMClient` 或 HTTP 模拟传输。真实 API 运行需要显式配置。

分块的 `content` 是本块识别输入。`context` 含上级标题引用、相关块引用、相邻摘录和后续表格块所需的表头。通过 `slices` 可将分割片段定位到 `DocumentBlock.content` 的字符区间。默认 Token 数为估算，可传入实际模型的 Token 计数函数。报告列出超过目标值的块、解析缺口、排除原因以及未被分块覆盖的有效文字。用户指定范围会传给全局理解，本模块保留全部可处理正文供后续定位。

DOCX 使用段落、表格及单元格位置，PDF 使用页码及坐标，TXT 和 Markdown 使用行号。Markdown 表格保留源标记与结构化单元格；DOCX 和 PDF 表头区分显式、推断和未知。图片保留持有位置和可获取的引用或替代文字。当前待补能力包括 OCR、复杂图纸理解、点阵或字形公式的恢复、复杂 PDF 版面还原，以及 DOCX 附属部件和嵌套结构的完整解析。

## 第三步 七要素与超边候选识别

新运行通过 OpenAI 兼容接口调用模型时，每个分块依次识别实体、属性与关系、其余四个要素及超边。每个阶段使用业务提示词和独立的 Instructor `response_model`。默认 JSON 对象模式由 Instructor 根据 Pydantic 模型生成输出说明并在本地验证回复。候选和主张的引文须能回查当前块原文或表格单元格。通过校验的阶段结果会保留，即使同一块的其他阶段失败。复杂条件以待形式化文本保留，供后续审核和构建。

提示词集中保存在 `prompts/`，由 `services/prompt_loader.py` 统一加载。分阶段识别使用 `staged_*.md`，上位概念归纳使用 `concept_generalization.md`。阶段拼接顺序和文件职责见 `prompts/README.md`。带 DEPRECATED 标记的旧识别提示词保存在 `prompts/deprecated/`，供历史检查点续跑使用。请求前日志记录提示词文件和实际消息字符数。

```python
from identification.pipeline import identify_document, load_processed_document

processed = load_processed_document("/path/to/preprocessing-run")
result = identify_document(processed)
print(result.output_directory, result.report.status)
```

核心响应模型位于 `schemas/extraction.py`，包括 `EntityExtraction`、`AttributeExtraction` 和 `RelationExtraction`，三者的 `evidence` 都必填且不能为空。`services/instructor_client.py` 包装 OpenAI SDK。`identification/staged.py` 将阶段响应转换到既有的 `IdentificationResult`，再由 `identification/pipeline.py` 并发处理各块。

也可直接把第二步的 `ProcessingResult` 传给 `identify_document`。使用与第二步相同的 `ONTOLOGY_LLM_MODEL`、`ONTOLOGY_LLM_BASE_URL`、`ONTOLOGY_LLM_API_KEY` 和超时重试设置。对已保存的第二步工件使用以下命令。

```bash
python -m identification /path/to/preprocessing-run --workers 2
python -m identification /path/to/preprocessing-run --resume-from /path/to/identification-run
```

每个预处理运行的 `identification/run-*/` 下保存六份汇总 JSON，以及逐块检查点和运行清单。块内 ID 转为带文档块命名空间的稳定 ID，候选池保留原始候选。组织阶段按文档类型目录和候选的名称、定义及语义信息归并，并保留各块的证据。默认关闭模型消歧。继续运行时复用与当前识别协议匹配的检查点。要使用新的类型目录和提示词处理旧文档，请启动一次新的识别运行。检查点记录各阶段、原始回复、校验状态和可用 Token 用量。用 `--max-chunk-tokens` 和 `--max-request-tokens` 可调整识别预算。

程序执行证据、结构和引用校验，并拦截缺乏规范原文支持的数值强制要求和明显条件性发生陈述。复杂领域解释、跨块概念匹配、语义质量以及超边是否确有复用价值仍需审核。Mock 工件只用于结构和流程验证。

## 第四阶段至端到端构建

在项目目录用一条命令处理文档。脚本使用项目自己的 `.venv`，自动加载 `.env`，产物默认写入项目的 `outputs/`。

```bash
./run.sh "/path/to/工业文档.docx" --workers 2
```

首次在新机器上部署时，用 `uv venv .venv` 创建隔离环境，再用 `uv pip install -r requirements.txt` 安装基础依赖。已下载的 BGE-M3 权重可放入 `.models/bge-m3`，也可以用 `ONTOLOGY_EMBEDDING_MODEL` 指定路径。脚本会把 `ONTOLOGY_ROBOT` 传给构建命令。`--scope`、`--output` 和 `--robot` 参数可以直接追加到启动命令。

终端显示识别块数、候选归并和编译进度。模型消歧启用时还会显示已恢复的判断和每批比较数量。核心抽取使用短证据编号和原文引句，程序恢复完整证据定位。默认每个块最多同时占用一个工作线程，每个阶段允许一次结构或证据校验补判。SDK 会单独处理配置允许的传输重试。

默认构建复用识别阶段的类型定义和已有证据关联。CLI 追加 `--semantic-review` 可启用模型消歧、关联补充、上位归纳和定义精修。消歧在默认 `32000` 估算 Token 预算内优先合并成一个请求。超过预算会拆分，回复缺失、重复或格式无效的比较会再分批补判。运行报告记录调用数、检查点命中数、失败比较和供应商报告的 Token 用量。

已确认网关支持 `thinking` 参数时，可用 `ONTOLOGY_LLM_IDENTIFICATION_THINKING=disabled` 减少候选识别的额外推理。此选项仅用于逐块候选识别，留空使用供应商默认行为。

专业定义生成阶段也可单独设置 `ONTOLOGY_LLM_DEFINITION_THINKING=disabled`。两项开关互不影响，留空均沿用供应商默认行为。只有模型接口支持 `thinking` 参数时才设置。

中断后可追加 `--resume-from` 接着处理同一份文档。传入终端打印的识别检查点目录，已完成分块会被复用，启用消歧时也可复用已保存的判断。`--disambiguation-context-tokens` 可按所用模型的上下文调整单次消歧预算。

```bash
./run.sh 1.docx --resume-from /path/to/identification/run-id
```

接续已有预处理和识别产物可以运行以下命令。带 `--lexical-only` 时只做词法召回和草稿组织，保留需要模型判断的候选。

```bash
python main.py organize /path/to/preprocessed --identification-run /path/to/identified --output /path/to/organized --lexical-only
python main.py finish /path/to/preprocessed --identification-run /path/to/identified --organization-run /path/to/organized --robot /path/to/robot
python main.py recompile /path/to/ontology_ir.json --output /path/to/recompiled
python main.py revalidate /path/to/build-run --robot /path/to/robot
python main.py report /path/to/build-run
```

配置已有 LLM 环境变量后，`python main.py build industrial.docx --scope "业务范围"` 执行完整链路。Embedding 服务使用可选的 `ONTOLOGY_EMBEDDING_*` 环境变量，未配置时报告词法召回。经审核的结构化约束由同一 IR 编译。若约束的适用范围恰好覆盖目标类，需显式设置 `scope_is_target_class`，其余范围留待形式化。既有候选映射可定位确定的旧 ID，修改均有审计记录。

### 审核通过后的 OWL 类型转换

IR 中单个概念的 `review_status` 为 `confirmed` 时，`recompile` 在其原 IRI 上按七要素类型声明 OWL 实体。Attribute 使用 `owl:DatatypeProperty`，Relation 使用 `owl:ObjectProperty`，Entity、Action、State、Event、Rule 使用 `owl:Class`。属性与关系保留原标签、定义和证据。旧 `property/…` IRI 会迁移到原概念 IRI，编译报告列出映射。已确认的同类属性层级、等价和互斥编译成属性公理。IR 派生的 SHACL 路径和条件查询也使用迁移后的 IRI。

已有经审核的 Turtle 可以单独生成发布前文件。命令要求所有带 `industrial:elementType` 的候选都有唯一的 `industrial:reviewStatus "confirmed"`，并写入一个新的文件。它不会推断属性定义域、关系端点或审核结论。另有 IR 时，优先使用 `recompile` 同步生成 OWL、SHACL 和业务规则。

```bash
.venv/bin/python main.py prepare-release reviewed-candidates.ttl \
  --output formal-ontology.ttl --robot /path/to/robot
```

`--robot` 可按需提供。显式提供时，OWL 2 DL profile 和 HermiT 都要通过才写出结果。未提供时，命令返回未运行 OWL 推理的检查记录。

### 本地 Hugging Face BGE-M3

在已有项目虚拟环境中安装可选依赖。Linux CPU 环境可以先装 CPU 版 PyTorch。

```bash
python -m pip install 'torch>=2.6,<3' --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-embedding.txt
```

在 `.env` 中设置 `ONTOLOGY_EMBEDDING_PROVIDER=huggingface`。`ONTOLOGY_EMBEDDING_MODEL` 默认是 `BAAI/bge-m3`，也可填写已下载的权重目录。`ONTOLOGY_EMBEDDING_DEVICE` 默认为 `cpu`。CLI 启用 `--semantic-review` 时使用向量召回。首次推理可下载公开权重，之后在本地计算向量。文档理解、分块识别和可选语义精修继续使用 `ONTOLOGY_LLM_*` 设置。

组织阶段综合比较字符串相似度、稠密余弦相似度和 BGE-M3 稀疏词项权重的余弦相似度。`organization_report.json` 的 `embedding_modes` 列出实际使用的向量类型。依赖或模型加载失败时，报告 `embedding_fallback`，并使用字符串匹配继续组织。

本地服务使用 `python -m uvicorn api.main:app --host 127.0.0.1`。构建接口接受原始文件内容，例如 `curl --data-binary @sample.txt "http://127.0.0.1:8000/ontology/build?filename=sample.txt"`。任务接口提供状态、报告、文件清单与下载。当前 API 使用本地执行队列与文件落盘，服务重启后的在途任务需从已保存阶段重新运行。

实际测试、样例产物及未验证项记录在 [独立验证报告](docs/validation-report.md)。
