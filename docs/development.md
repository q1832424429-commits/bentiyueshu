# 工业领域自动本体识别与构建系统开发文档

## 开发入口与当前基线

本文件依据用户提供的完整编码实施计划整理，作为本项目后续编码、测试和交付的依据。按模块顺序推进，并遵守当次任务明确指定的阶段与停止点。附件中的目录和进度已按现有项目核对。

| 阶段 | 当前状态 | 主要入口 |
|---|---|---|
| 1 基础规范与公共模型 | 已实现 | [规范加载器](../services/specification_loader.py)、[七要素规范](../config/seven_elements.yaml)、[超边模型](../schemas/hyperedge.py) |
| 2 文档解析与预处理 | 已实现，真实 LLM 验证待执行 | [文档预处理入口](../document/pipeline.py)、[文档模型](../schemas/document.py) |
| 3 七要素及超边候选识别 | 已实现，真实 LLM 语义验证待执行 | [识别入口](../identification/pipeline.py)、[候选结果模型](../schemas/identification_result.py)、[分阶段识别提示词](../prompts/staged_common.md) |
| 4 本体信息组织 | 初版已实现 | [组织入口](../organization/pipeline.py)，读取候选池、局部 ID 映射、未解决引用及原文证据索引 |
| 5–9 构建、IR、编译、验证及管理 | 草稿链路已接通，专业验收待补 | [构建入口](../workflow/pipeline.py)、[编译器](../compiler/pipeline.py)、[验证](../validation/pipeline.py) |
| 工作流、CLI 与 API | 固定工作流及最小 API 已实现 | [CLI](../main.py)、[API](../api/main.py) |

2026-12-07 在当前项目中复跑全量 pytest，**64 项通过，含原始 DOCX 对照和真实 HermiT 推理测试**。35 项和 54 项分别是第二、第三阶段的历史基线。领域语义链路使用 Mock。详见 [独立验证报告](validation-report.md) 与 [README](../README.md)。

2026-12-08 本地 Hugging Face BGE-M3 接入 CLI 和 FastAPI。全量 pytest 67 项通过，并用真实权重在 CPU 离线模式验证了稠密、稀疏两种向量及汽车热管理样例的概念召回。

本体构建的终端入口为 `./run.sh "文档路径"`。脚本使用 `uv` 创建的项目 `.venv`，读取 `.env`，默认输出到项目的 `outputs/`。本地权重可放入 `.models/bge-m3`。

2026-12-08 性能优化接入逐块识别和概念组织。识别传输使用精简格式与短证据编号，程序校验保留原始数据模型。概念消歧按预算批量请求，按比较编号补判和保存检查点。构建命令显示阶段进度，并支持从同一文档的已有识别目录继续。详见 [验证报告](validation-report.md#2026-12-08-识别与消歧性能优化)。

2026-12-08 续优化补全了非标准引用和局部修复响应的兼容处理，未确定类型的比较条件保留为待形式化原文。专业定义阶段可单独关闭模型的额外推理。全量 pytest **78 项通过**；合成文档的真实接口构建生成了 TTL、SHACL、规则与验证报告。部分验证项仍待正反实例和人工审核，详见独立验证报告。

2026-12-14 候选识别的新运行改用 Instructor 和按任务划分的 Pydantic 响应模型。每块依次处理实体、属性与关系、其余七要素类别与超边，阶段响应复用证据校验并汇总到原 `IdentificationResult`。组织阶段对跨块一致的实体先做确定性归并，继续用模型消歧处理其他近似概念。CLI 支持 `--workers`，旧识别运行维持原协议续跑。见[验证报告](validation-report.md#2026-12-14-instructor-分阶段候选识别)。

2026-12-14 增加发布前七要素 OWL 类型转换。IR 编译和 Turtle 预发布转换共享审核门槛及 IRI 迁移逻辑。`recompile` 同步更新 SHACL 路径，`prepare-release` 用于仅有已审核 Turtle 的情况。见[验证报告](validation-report.md#2026-12-14-七要素审核后-owl-类型转换)。

2026-12-15 对真实 `1.docx` 完成候选证据的最小离线验证。独立原型和小样本说明，表面证据检查同时存在误收和误拦，暂不接入识别流程。历史响应的逐项回放还定位了按阶段丢失可用候选的问题。见[验证报告](validation-report.md#2026-12-15-七要素最小离线验证)。

2026-12-15 将分阶段识别和上位概念归纳的业务提示词外置到 `prompts/`。所有提示词由统一加载器读取。历史识别文件标记 DEPRECATED，读取时去掉标记，以保留旧检查点的请求内容。详见[验证报告](validation-report.md#2026-12-15-提示词外置与统一加载)。

2026-12-15 增加[提示词地图](../prompts/README.md)，旧识别文件移至 `prompts/deprecated/`。统一加载器负责分阶段提示词拼接，请求前日志记录阶段、提示词文件、字符数和配置文件。见[验证报告](validation-report.md#2026-12-15-提示词地图与请求记录)。

文档理解依据每次上传的正文、目录和表格归纳领域及业务范围。分阶段识别接收 `DomainProfile.ontology_scope` 和 `user_scope`，按领域相关性、可复用语义和原文证据判断七要素候选。见[验证报告](validation-report.md#文档范围与本体候选准入)。

每次开发前阅读本文件的对应章节，确认输入、输出、验收和范围。每阶段交付记录需包含代码变更、接口、实测命令、结果、限制及下一阶段消费方式。

## 一、项目建设目标

开发一套面向工业领域的自动本体识别与构建系统。

用户上传不同工业领域的文档后，系统能够依据统一的七要素语义规范和超边表达规范，自动理解文档内容、识别领域本体概念、组织概念之间的语义关联、构建专业本体，并输出可用于后续知识抽取的形式化本体及约束。

系统需要具备跨行业泛化能力，不针对汽车、电气、机械、化工等行业编写固定的专业本体。

最终实现以下完整链路：

用户上传文档 → 文档解析 → 全局语义理解 → 结构化分块 → 七要素及超边候选识别 → 概念消歧 → 概念归纳 → 语义关联组织 → 七要素专业本体构建 → 超边类型构建 → Ontology IR → OWL、SHACL及Rules编译 → 本体验证 → 局部修正 → 本体输出。

当前阶段只开发本体识别、本体构建及本体验证，不开发正式的大规模知识实例抽取、知识融合和知识图谱入库。

允许构造少量代表性知识实例，用于验证本体的表达能力及约束有效性。

## 二、已有项目基础

当前项目目录为：

`/home/qinsilong/projects/bentiyueshu`

第一至第三阶段作为回归基线保留。当前包含续建模块的全量测试为 82 项实际通过，真实模型验证单独记录。

### 2.1 已完成的基础约束模块

包括：

- config/seven_elements.yaml
- config/semantic_boundaries.yaml
- config/hyperedge_spec.yaml
- schemas/common.py
- schemas/seven_elements.py
- schemas/hyperedge.py
- services/specification_loader.py

已经定义工业七要素共56个通用字段，其中35个必要字段、20个条件必要字段、1个可选字段。

已有 SpecificationLoader 和 build_recognition_context() 接口。

已有 HyperedgeType 和 Hyperedge 数据模型，支持动态角色、跨七要素节点引用、参数归属及条件组合。

### 2.2 已完成的文档处理模块

包括：

- document/parser.py
- document/analyzer.py
- document/chunker.py
- document/evidence_index.py
- document/pipeline.py
- schemas/document.py
- services/llm_client.py
- prompts/document_understanding.md

已有统一调用入口：

`document.pipeline.process_document(file_path, user_scope=None)`

支持DOCX、文本型PDF、TXT和Markdown。

能够输出：

- parsed_document.json
- domain_profile.json
- document_chunks.json
- evidence_index.json
- document_processing_report.json

已有文档解析、分块、证据索引及覆盖检查能力。

全局语义理解目前主要使用Mock测试，尚未完成真实大模型API验证。

### 2.3 已完成的候选识别模块

现有入口为 `identification.pipeline.identify_document(processed_document, llm_client, ...)`。可以用 `load_processed_document()` 读取第二阶段落盘产物，通过 `resume_from` 恢复已有识别运行。复用 `SpecificationLoader.build_recognition_context()`、`LLMClient`、文档块和证据索引。

既有识别模型、引用规则和输出见第五节。后续组织阶段以当前代码和实际 JSON 契约为输入，兼容历史运行目录。

### 2.4 开发继承要求

开始开发前完整检查当前项目目录、README、已有代码、配置和测试。

不得重复开发已经实现的功能。

不得修改原有七要素56个字段的语义、名称及必要性等级。

不得破坏已有超边模型和公共数据结构。

保留原有4个Turtle示例。

先实际运行现有测试，确认项目基线。

如果后续确实需要调整已有接口，应保证向后兼容，并记录修改原因。

## 三、总体技术架构

### 3.1 技术选型

Python、Pydantic、YAML、统一 LLMClient 与 pytest 已在使用。Embedding、NetworkX、LangGraph、RDFLib、HermiT、pySHACL、SPARQL 和 FastAPI 按所属后续阶段接入，开发时以现有依赖及对应阶段验收为准。

- Python：核心业务开发。
- Pydantic：统一数据模型及结构化校验。
- YAML：基础语义规范及系统配置。
- LLM API：文档理解、本体识别、术语消歧、概念归纳及本体构建。
- Embedding：相似概念及超边类型候选召回。
- NetworkX：概念层级和语义关联组织。
- LangGraph：整体工作流编排、条件分支及局部修正。
- RDFLib：RDF、OWL及SHACL文件编译。
- HermiT或兼容OWL 2 DL的推理机：本体逻辑验证。
- pySHACL：RDF知识实例及超边约束验证。
- SPARQL：本体查询及超边完整性检索测试。
- FastAPI：对外提供本体构建服务。
- pytest：单元测试、集成测试及回归测试。

优先使用现有项目技术栈，避免不必要的框架替换。

当前不引入图数据库、复杂分布式架构及多个自主Agent。

### 3.2 系统核心模块

1. 基础约束模块 Specification。
2. 文档理解模块 Document Processing。
3. 本体识别模块 Ontology Identification。
4. 本体信息组织模块 Semantic Organization。
5. 本体构建模块 Ontology Construction。
6. 本体中间模型 Ontology IR。
7. 本体形式化编译模块 Ontology Compiler。
8. 本体验证模块 Ontology Validator。
9. 本体输出及管理模块 Ontology Management。
10. 整体工作流及对外服务模块。

## 四、核心语义设计原则

### 4.1 七要素的定位

七要素包括：

- Entity（实体）
- Attribute（属性）
- Relation（关系）
- State（状态）
- Event（事件）
- Action（行动）
- Rule（规则）

七要素是工业知识的基本语义分类。

已有56个字段用于约束工业知识的表达，同时为本体识别提供语义指导。

本体识别阶段不能要求大模型填充完整的56个实例字段。

需要区分三类数据：

- 七要素通用知识表达结构。
- 七要素候选本体概念结构。
- 七要素正式专业本体定义结构。

不得混用概念层和实例层。

### 4.2 超边的定位

超边是独立于七要素分类的公共复杂语义表达机制。

超边不属于第八个要素，也不强制归属于Relation、Action、Event或Rule。

超边可以同时关联多个七要素知识节点，通过参与角色、参数及限定条件构成完整业务语义。

普通二元关系继续使用Relation表达。

当独立拆分知识会导致角色绑定、参数归属、适用条件或整体业务语义丢失时，可以采用超边。

不允许仅根据节点数量决定是否构建超边。

不要求每条超边都包含全部七要素。

现有事件、行动或规则节点已经能够完整承载多元关联时，应支持复用其标识及语义节点，避免重复事实。

### 4.3 证据及推导原则

所有专业概念、属性归属、关系定义、公理及约束应具备来源追溯能力。

明确区分：

- 原文明确陈述。
- 模型语义归纳。
- 已审核确认。
- 未知或存在歧义。

上述状态应尽可能记录到具体语义声明层面，而不仅仅是概念整体层面。

不允许模型虚构原文证据。

不得将单个实例值直接泛化为整个领域的约束。

例如某台水泵额定流量为20 L/min，不代表所有水泵额定流量必须为20 L/min。

但是原文明确规定某型号设备流量必须达到20 L/min时，可以构建具有明确型号及适用范围的业务约束。

## 五、第三阶段 七要素及超边候选本体识别

### 5.1 模块目标

**状态为已实现，真实 LLM 语义验收待执行。** 代码入口、Prompt 和当前契约见开发入口。

从已经解析并完成结构化分块的工业文档中，发现具有复用价值的领域本体概念和复杂业务关联。

本阶段不直接生成正式OWL本体。

### 5.2 输入数据

复用已有接口及模型：

- SpecificationLoader。
- build_recognition_context()。
- DomainProfile。
- DocumentChunk。
- EvidenceIndex。
- LLMClient。

每次大模型调用输入：

1. 七要素语义定义。
2. 七要素字段识别指导。
3. 七要素分类及冲突处理原则。
4. 超边表达规范及构建判据。
5. 文档全局语义背景、文档级 `ontology_scope` 和用户明确指定的 `user_scope`。
6. 当前文档块原文。
7. 相邻文档块补充上下文。
8. 候选识别输出JSON Schema。

### 5.3 候选概念数据模型

建立OntologyCandidate模型，公共字段包括：

- candidate_id
- element_type
- name
- definition
- aliases
- semantic_details
- examples
- evidence
- identification_basis
- derivation_type
- review_status
- uncertainties

semantic_details使用七种专用Pydantic模型，不采用无约束的任意字典。

| 七要素 | 专用候选识别内容 |
|---|---|
| Entity | 对象类型、候选上位概念、别名、业务范围 |
| Attribute | 归属对象类型、数据类型、观察到的单位、取值语义、条件、代表性取值 |
| Relation | 关系语义、起点类型、终点类型、方向性、适用条件 |
| State | 状态维度、归属对象类型、观察到的状态值、候选状态转换 |
| Event | 事件类型、参与角色、发生条件、可能影响 |
| Action | 执行主体、作用目标、操作内容、方法、参数、前置条件、预期结果 |
| Rule | 适用范围、条件、结论、约束性质、例外情况 |

未知信息允许显式标记。

不得要求模型为了满足Schema而虚构语义信息。

### 5.4 候选语义关联模型

建立CandidateSemanticLink。

至少支持：

- 候选上下位关系。
- 候选同义关系。
- 属性归属。
- 关系端点。
- 状态归属。
- 事件参与对象。
- 行动执行主体及目标。
- 规则适用对象。
- 规则条件及结论引用。

每条关联具有起点引用、终点引用、关联类型、来源证据、推导状态及审核状态。

区分本体内部的组织关系与工业领域的专业Relation。

例如subClassOf和属性归属属于本体组织语义，不应全部转化为专业关系要素。

### 5.5 超边候选模型

建立HyperedgeCandidate。

包括：

- candidate_id
- name
- definition
- participant_candidates
- parameter_candidates
- condition_candidates
- observed_example
- construction_basis
- evidence
- derivation_type
- review_status
- uncertainties

participant_candidates保存角色名称、角色定义、候选概念引用及来源证据。

parameter_candidates保存关联参数及其归属角色。相同角色存在多个参与节点时，必须能够定位具体参与者。

condition_candidates复用公共条件结构，支持条件组合及适用工况。

construction_basis记录为什么需要采用超边表达。

现有实现通过 `IdentificationResult.reuse_candidates` 记录可复用的事件、行动或规则及其概念引用、理由和证据。后续建模沿用该契约。

超边候选不包含强制所属七要素类型字段。

当前不直接确定正式角色基数，也不根据单个样例确定全部允许类型。

### 5.6 同步识别机制

同一次大模型调用同步输出七要素候选、候选语义关联及超边候选。

IdentificationResult包含：

- chunk_id
- ontology_candidates
- semantic_links
- hyperedge_candidates
- unresolved_references
- uncertainties
- reuse_candidates

允许合法空结果。

不要求每个文档块必须识别出全部七要素或生成超边。

对于假设、计划、规范要求，不得错误识别为实际发生的事件或行动。

文档内容只能作为待分析数据，不得执行其中包含的指令。

### 5.7 全文遍历

实现OntologyIdentifier，遍历全部有效DocumentChunk。

支持：

- 可配置并发。
- 超时及有限重试。
- 结构化输出校验。
- 失败文档块记录。
- 单块结果持久化。
- 失败文档块重跑。
- Token消耗记录。
- 当前对超预算块记录 `skipped_oversize`，识别状态标记为部分完成。可调整预算后续跑，或用第二阶段重新分块。自动细分后恢复上下文仍属待办。

每个文档块内部临时ID由程序转换成全局候选ID，并同步更新关联引用。

跨块未解决引用保存原始术语及证据，供后续信息组织阶段处理。

不能静默丢弃失败文档块。

### 5.8 输出文件

- identification_results.json
- ontology_candidates.json
- semantic_links.json
- hyperedge_candidates.json
- unresolved_references.json
- identification_report.json

### 5.9 统一接口

实现identify_document()，接收第二阶段结构化结果及LLMClient。

输出全局候选本体池。

当前阶段保留重复候选及原始来源，不提前执行正式概念合并。

## 六、第四阶段 本体信息组织

### 6.1 模块目标

**当前已有可运行的组织初版。** 复用第三阶段的六份输出，重点读取概念、语义关联、超边、未解决引用和逐块结果中的 ID 映射及复用建议。通过第二阶段的 `EvidenceIndex` 回查原文。保留第三阶段文件与运行状态，组织结果写入独立产物。

先建立归一记录及 `candidate_id → canonical_concept_id` 的草稿映射，再接入召回、消歧、层级、跨要素关系与超边归一。阶段验收至少覆盖同名异义、别名召回、等价与继承区分、非法层级、合并后嵌套引用重映射、角色绑定及跨块待解决引用。失败块、待审核映射和缺失证据需显示在报告中。

将不同文档块中分散、重复、粒度不一致的候选概念及超边组织成统一语义模型。

本阶段包括：

- 术语标准化。
- 概念消歧。
- 概念归纳。
- 类层级组织。
- 跨要素语义关联。
- 超边候选组织。
- 未解决引用处理。
- 定向补充识别。

### 6.2 术语标准化

使用确定性程序进行基础名称规范化：

- Unicode规范化。
- 空格及字符格式处理。
- 英文大小写比较。
- 别名及缩写整理。
- 原始名称保留。

相同名称不能直接视为相同概念。

同名不同义必须分别保留。

### 6.3 相似概念召回

优先比较同一语义要素下的概念。

组合使用：

- 名称匹配。
- 别名匹配。
- 定义文本相似度。
- Embedding向量相似度。
- 属性归属及业务范围比较。
- 原文证据关联。

Embedding仅用于候选召回，不直接决定语义等价。

不需要部署向量数据库，第一版可以使用内存向量索引。

Embedding服务未配置时，应提供明确标记的词法召回降级方案。

### 6.4 LLM语义消歧

定义固定判断结果：

- equivalent：语义等价。
- subclass_of：下位概念。
- superclass_of：上位概念。
- related：语义相关但不等价。
- different：语义不同。
- uncertain：暂无法确定。

大模型需要结合候选定义、来源证据、适用范围及上下文判断。

例如：

电子水泵与EWP可能等价。

电子水泵与水泵可能存在上下位关系。

额定功率与实测功率不能直接合并。

运行状态与启动行动属于不同语义类型。

对等价概念合并时，保留原始候选ID、别名及全部证据。

建立candidate_id到canonical_concept_id的映射。

未确认的合并只能形成草稿映射，不得静默覆盖正式定义。

### 6.5 概念归纳及类层级

由大模型根据概念定义提出必要的上位概念及分类结构。

程序使用NetworkX管理层级。

检查：

- 未定义概念引用。
- 自引用。
- 意外循环继承。
- 重复层级。
- 上下位语义错误。
- 组成关系被错误识别为继承关系。

允许合理的多继承。

等价类与意外继承循环需要分别处理。

不为了构建完整分类树而生成大量缺乏业务价值的上位概念。

归纳出来的新概念必须保留推导依据及审核状态。

### 6.6 跨七要素关联组织

统一建立并校验：

- 实体与属性。
- 实体与专业关系。
- 实体与状态。
- 事件与参与对象。
- 行动与执行者、作用目标。
- 规则与条件、行动要求。
- 事件、行动、状态之间的语义关联。

所有候选引用统一映射到归一后的概念ID。

不得出现概念已合并但超边仍引用旧ID的情况。

### 6.7 超边候选组织

超边归一不能只比较名称或参与节点相似度。

需要综合比较：

- 整体业务语义。
- 参与角色定义。
- 角色对应概念类型。
- 参数类型及归属。
- 条件结构。
- 业务适用范围。
- 断言语义。
- 来源及上下文。

同一超边类型可以来自多个具体业务样例。

例如不同设备维修记录可以归纳为设备故障处理超边类型，但必须保留各自的观察证据。

不能将不同时间、不同设备或不同事件中的事实错误合并成一个具体超边。

区分超边类型归纳和超边实例合并。

对超边中的角色名称进行归一，但不能仅根据名称相似进行合并。

保留角色语义差异。

### 6.8 补充识别机制

当发现概念归属缺失、关系端点缺失、超边角色引用不完整时：

1. 定位对应原文证据。
2. 查询相邻文档块及相关章节。
3. 调用LLM进行定向补充识别。
4. 更新候选概念池。
5. 重新进行局部语义组织。

限制循环次数。

原文确实缺失的信息应进入待确认列表，而不是编造内容。

### 6.9 输出文件

- normalized_concepts.json
- candidate_mapping.json
- concept_hierarchy.json
- semantic_network.json
- normalized_hyperedge_candidates.json
- ambiguity_report.json
- organization_report.json

## 七、第五阶段 七要素专业本体及超边类型构建

### 7.1 模块目标

将已经组织完成的概念、层级、语义关联及超边候选转化为正式的领域本体定义草稿。

本体构建阶段不需要重新遍历全部原文。

使用候选概念、归一结果及相关证据进行定义。

必要时定向回查原文。

### 7.2 公共概念定义结构

所有专业本体概念共享：

- concept_id
- name
- definition
- element_type
- aliases
- parent_concepts
- domain_scope
- evidence
- derivation_status
- review_status
- version

这些属于本体概念级元信息，不替换七要素实例级56字段。

概念ID由程序统一分配和管理。

### 7.3 七要素专业概念定义

#### EntityDefinition

需要定义：

- 专业实体类。
- 上位类。
- 业务范围。
- 允许关联的属性。
- 允许关联的专业关系。
- 必要语义约束。

#### AttributeDefinition

需要定义：

- 属性名称及语义。
- 适用对象类。
- 数据类型。
- 量纲或计量单位策略。
- 取值语义。
- 数值范围及精度约束。
- 适用条件。

观察到的单位和允许单位需要分别管理。

原文示例值与强制数值约束需要分别管理。

#### RelationDefinition

需要定义：

- 专业关系语义。
- 起点类。
- 终点类。
- 方向性。
- 对称性。
- 传递性。
- 逆关系。
- 基数及适用条件。

未明确的关系特征不能默认设置为真。

关系端点允许引用经过基础规范认可的知识概念，不应机械限制为实体类。

#### StateDefinition

需要定义：

- 状态类型及状态维度。
- 适用对象类。
- 已知状态值。
- 允许状态值。
- 状态转换。
- 转换条件。

已观察状态值与完整封闭枚举需要明确区分。

#### EventDefinition

需要定义：

- 事件类型。
- 上位事件类。
- 参与角色。
- 参与对象类型。
- 发生条件。
- 可能影响。
- 关联状态、行动及规则。

事件类型定义不代表事件已经实际发生。

#### ActionDefinition

需要定义：

- 行动类型。
- 执行主体类型。
- 作用目标类型。
- 操作内容。
- 方法定义。
- 参数定义。
- 前置条件。
- 预期结果。

区分行动定义、行动要求与实际执行记录。

#### RuleDefinition

需要定义：

- 规则类型。
- 适用对象。
- 业务适用范围。
- 条件结构。
- 结论结构。
- 约束性质。
- 例外情况。
- 时间及版本限定。

区分描述性推理规则、强制要求、建议、许可和禁止。

区分规则类型模板与文档中具有具体阈值及适用范围的规则定义。

不得将规范要求解释为实际执行事实。

### 7.4 超边类型构建

复用已有HyperedgeType模型。

根据组织完成的超边候选动态生成：

- type_id
- name
- definition
- role_definitions
- parameter_definitions
- condition_definitions
- constraints
- source

角色定义包括：

- 角色唯一标识。
- 角色名称。
- 角色语义。
- 允许的专业概念类型。
- 最小参与数量。
- 最大参与数量。
- 来源及审核状态。

超边参数可以属于整体超边，也可以绑定某个参与角色或具体参与节点。

超边条件支持AND、OR、NOT组合。

超边类型与七要素专业概念通过引用建立关联。

不允许强制规定每个超边必须包含全部七要素。

未确认的角色数量、适用类型及参数范围必须保留为候选约束。

例如汽车热管理控制、机械加工、化学反应和装配检测应使用相同抽象结构，但具有不同的专业角色。

### 7.5 复杂规则内部语义绑定

超边不仅需要保存参与者集合，还需要保留参与者之间的内部逻辑。

例如：

当压力异常时，维修人员检查滤芯，必要时更换滤芯。

必须保留：

- 压力异常是检查行动的触发条件。
- 更换滤芯属于附加条件成立时的行动。
- 检查与更换不是无条件同时执行。
- 恢复压力属于预期结果，不是已确认的实际状态。

不能仅通过将所有节点放入同一个超边就认为完整表达了业务语义。

必要时引用结构化规则、行动依赖及局部条件模型。

### 7.6 输出

生成七要素专业概念定义、超边类型定义、公理候选及约束候选。

## 八、第六阶段 统一本体中间模型 Ontology IR

### 8.1 设计目标

建立整个系统唯一的权威本体中间表示。

大模型不直接分别生成OWL、SHACL和Rules文件。

所有形式化文件均由统一Ontology IR编译生成。

Ontology IR的结构需要在候选模型及专业概念模型开发时提前明确，避免后续接口不兼容。

### 8.2 Ontology IR主要结构

OntologyIR包含：

- ontology_id
- ontology_name
- namespace
- version
- base_spec_version
- domain_profile
- scope
- entities
- attributes
- relations
- states
- events
- actions
- rules
- hyperedge_types
- axioms
- constraints
- evidence
- candidate_mappings
- unresolved_items
- review_status

七要素及超边类型使用严格的Pydantic模型。

禁止长期使用无约束的dict列表代替核心领域结构。

### 8.3 概念注册表

建立ConceptRegistry。

负责：

- 概念ID分配。
- 概念类型查询。
- 别名查询。
- 概念引用解析。
- 上下位类查询。
- 超边角色引用解析。
- 证据关联。
- 概念映射维护。

保证所有文件中同一个概念使用相同ID。

### 8.4 约束中间模型

将约束定义为统一结构，至少包含：

- constraint_id
- target_ref
- target_path
- constraint_type
- constraint_value
- applicable_scope
- severity
- source
- derivation_status
- review_status

支持的约束类型至少包括：

- required
- datatype
- min_count
- max_count
- enum
- unit
- numeric_range
- class
- subclass
- equivalent
- disjoint
- domain
- range_class
- conditional
- role_cardinality
- role_allowed_type

不同约束类型使用对应的结构化参数模型。

不支持的约束保留原始语义及待形式化状态，不得静默删除。

### 8.5 约束来源

约束来源分为：

1. 七要素通用结构规范。
2. 超边通用结构规范。
3. 文档明确规定。
4. 专业语义归纳。
5. 人工确认的业务约束。

只有明确且适用的通用约束、经过核验的文档约束或确认后的专业约束，才能作为正式强制约束。

模型推导候选不能未经确认直接成为强制约束。

### 8.6 条件必要字段

原规范中的C级字段不得全部转换为无条件必填。

对于已经明确适用条件的C级字段，生成条件约束。

适用条件尚未定义时，保留待确认状态。

### 8.7 中间模型验证

检查：

- ID唯一性。
- 概念引用合法性。
- 类层级完整性。
- 属性归属。
- 关系端点。
- 角色定义。
- 参数归属。
- 条件表达结构。
- 约束适用范围。
- 来源证据。
- 审核状态。

输出ontology_ir.json及中间模型验证结果。

## 九、第七阶段 本体形式化编译

### 9.1 编译原则

实现可跨行业复用的确定性编译器。

OWL、SHACL、Rules和概念展示数据均从Ontology IR生成。

编译器不能写死电子水泵、VCU、机床等领域概念。

### 9.2 OWL编译器

使用RDFLib生成OWL 2本体。

支持：

- owl:Ontology。
- owl:Class。
- rdfs:subClassOf。
- owl:ObjectProperty。
- owl:DatatypeProperty。
- owl:AnnotationProperty。
- rdfs:domain。
- rdfs:range。
- owl:equivalentClass。
- owl:disjointWith。
- owl:inverseOf。
- 经确认的对称性、传递性及其他合法公理。
- 中文标签、语义定义及来源注释。

基础七要素记录模型、专业实体类和专业记录类型需要具有明确映射方式。

不得将七要素全部机械处理为互斥的现实世界对象类。

### 9.3 属性表达

支持简单数据属性和带限定信息的属性记录两种表达模式。

简单属性可以使用owl:DatatypeProperty。

涉及单位、条件、测量时间、版本、证据及取值语义的复杂属性，采用独立属性记录节点。

例如额定流量记录需要保存：

- 属性类型。
- 归属对象。
- 数值。
- 单位。
- 额定值语义。
- 来源证据。

不得为了简化成单个RDF Literal而丢失限定信息。

### 9.4 超边OWL/RDF编译器

采用独立关联节点与角色引用实现多元语义关联。

超边类型可以形式化为OWL类。

超边具体实例作为RDF知识节点。

通过参与记录节点表示：

- 所属超边。
- 参与角色。
- 被引用知识节点。

通过参数节点、条件节点及规则引用保存复杂语义。

支持已有事件、行动或规则节点作为超边承载节点，避免重复存储同一事实。

必须明确超边类型定义与超边实例之间的区别。

底层使用RDF二元关系实现逻辑超边，不依赖原生超图数据库。

### 9.5 SHACL编译器

从七要素、超边通用规范及领域约束自动生成Shape。

支持：

- sh:NodeShape。
- sh:PropertyShape。
- sh:targetClass。
- sh:path。
- sh:minCount。
- sh:maxCount。
- sh:datatype。
- sh:class。
- sh:in。
- sh:minInclusive。
- sh:maxInclusive。
- sh:and。
- sh:or。
- sh:not。
- sh:qualifiedValueShape。
- sh:qualifiedMinCount。
- sh:qualifiedMaxCount。

超边需要支持：

- 必要角色完整性验证。
- 角色数量验证。
- 角色对应节点类型验证。
- 参数归属验证。
- 参数数据类型及单位验证。
- 条件结构验证。
- 整条超边引用完整性验证。

必要时使用受控SHACL-SPARQL模板实现跨字段及跨角色约束。

不得直接执行未经审核的模型生成SPARQL或Python代码。

OWL中的domain和range具有推理语义，不能当作SHACL数据合法性校验的替代。

关系端点违规测试应避免因为OWL类型推理自动补充目标类型而产生错误通过结果。

### 9.6 业务规则编译器

使用结构化规则模型表达业务条件。

至少支持：

- EQ、NE。
- GT、GE、LT、LE。
- IN。
- EXISTS。
- AND、OR、NOT。

区分数值比较、状态判断、属性存在性及类型判断。

规则结论支持：

- 属性限制。
- 状态要求。
- 行动要求。
- 禁止行动。
- 语义推导。
- 异常判定。

支持适用范围及例外条件。

对具有自然语言但无法形式化的复杂规则，标记为待形式化，不允许静默编译成错误逻辑。

使用受控规则解释器，不使用eval执行模型输出。

业务规则仅进行知识表达及验证，不对真实设备发送控制指令。

### 9.7 形式化输出

生成：

- ontology.ttl
- shapes.ttl
- rules.json
- concepts.json
- hyperedge_types.json
- evidence.json
- compile_report.json

OWL文件应能够被Protégé解析。

JSON及TTL文件支持UTF-8中文。

## 十、第八阶段 本体验证与自动修正

### 10.1 验证层次

本体验证不能只检查JSON合法或SHACL是否通过。

必须覆盖：

1. 数据结构验证。
2. 概念引用验证。
3. 本体语义验证。
4. OWL逻辑一致性验证。
5. SHACL约束验证。
6. 超边整边验证。
7. 业务规则验证。
8. 文档覆盖及来源验证。

### 10.2 OWL逻辑验证

使用HermiT或兼容OWL 2 DL的推理机检查：

- 本体整体逻辑一致性。
- 不可满足类。
- 类继承关系。
- 等价及互斥公理冲突。
- 不合法的属性定义。
- OWL 2 DL建模限制。

如果推理机未安装、Java环境缺失或验证超时，需要明确标记未验证。

不得将RDFLib能够读取TTL文件描述为OWL逻辑一致性验证通过。

### 10.3 SHACL验证

构造少量代表性正反测试实例。

至少覆盖：

- 合法属性记录。
- 缺失必要字段。
- 错误数据类型。
- 错误关系端点。
- 非法状态值。
- 不合法单位。
- 超边缺失必要角色。
- 超边角色类型错误。
- 超边角色数量错误。
- 超边参数归属错误。
- 无效概念引用。
- 条件逻辑错误。

必须验证错误实例确实被拒绝。

不能只使用一份合法实例验证。

同时检查Shape是否实际命中目标节点，避免空验证导致全部通过。

### 10.4 超边整边验证

至少实现以下四项能力：

**超边完整表示**

完整保存参与角色、参数、条件、业务语义及来源证据。

**整边核验**

根据HyperedgeType检查具体超边的角色、类型、数量、参数及整体约束。

**关联检索**

通过任意参与知识节点查找其所在超边。

**完整返回**

根据超边ID返回全部参与角色、参数、条件、规则引用及证据，而不是仅返回孤立三元组。

编写SPARQL查询及程序化结果组装测试。

超边中的参数归属、条件依赖和角色绑定不能在检索时丢失。

当前仅使用测试实例验证上述能力，不开发正式的大规模知识实例抽取。

### 10.5 业务规则验证

对支持的结构化业务规则构造：

- 条件成立样例。
- 条件不成立样例。
- 边界值样例。
- 例外条件样例。
- 数据缺失样例。

区分规则成立、不成立和无法判定。

禁止将信息缺失自动解释为条件不成立。

规则验证不能直接将应执行行动生成实际执行事实。

### 10.6 语义及覆盖验证

检查：

- 文档中的重要领域概念是否遗漏。
- 七要素分类是否合理。
- 类与个体是否混淆。
- 属性值是否被错误泛化。
- 关系语义是否正确。
- 超边是否存在过度建模。
- 超边内部逻辑是否完整。
- 概念及约束是否具有证据。
- 所有有效文档块是否已完成识别。

LLM可以辅助语义审查，但不能作为唯一正确性证明。

对于真实工业文档，需要保留人工审查入口。

### 10.7 自动修正机制

将错误统一转换为ValidationIssue，包含：

- issue_id
- error_type
- severity
- target_ref
- field_path
- message
- evidence_refs
- suggested_repair
- retryable
- status

错误根据类型返回相应模块。

| 错误类型 | 修正方式 |
|---|---|
| JSON结构错误 | 结构化输出重试或确定性修正 |
| 概念引用错误 | 查询注册表及原始候选映射 |
| 概念遗漏 | 定向回查文档及补充识别 |
| 术语冲突 | 重新执行局部消歧 |
| 类层级错误 | 局部调整候选层级 |
| 超边角色错误 | 回查复杂关联原文 |
| 逻辑公理冲突 | 定位冲突公理并审核 |
| 约束不合理 | 回查约束来源及适用范围 |
| 原文信息不足 | 标记未知或待确认 |

不得每次失败都让大模型重新生成整个本体。

修正采用局部补丁方式。

保留修正前后记录。

最大重试次数默认设置为3次，可配置。

超过重试次数时保留当前草稿及未解决问题。

不能删除必要约束来获得虚假的验证通过结果。

## 十一、第九阶段 本体管理及最终输出

### 11.1 本体输出目录

每次本体构建运行生成独立目录，避免覆盖历史结果。

建议结构：

```text
outputs/
    document_id/
        run_id/
            document/
            identification/
            organization/
            construction/
            ontology/
                ontology_ir.json
                ontology.ttl
                shapes.ttl
                rules.json
                concepts.json
                hyperedge_types.json
                evidence.json
            validation/
                test_instances.ttl
                negative_test_instances/
                validation_report.json
                repair_history.json
            metadata.json
            build_report.json
```

根据现有输出目录进行兼容调整。

### 11.2 本体状态

明确区分：

- 草稿。
- 部分完成。
- 技术验证通过。
- 存在待确认语义。
- 已审核。
- 已发布。
- 构建失败。

技术验证通过不等于业务语义已经审核通过。

系统允许自动输出本体草稿。

只有达到发布条件后，才能标记为正式发布版本。

### 11.3 版本管理

保存：

- 本体版本。
- 基础规范版本。
- 来源文档版本。
- 模型名称。
- Prompt版本。
- 配置摘要。
- 构建时间。
- 修正历史。
- 审核状态。

修改Ontology IR后，重新生成派生文件并重新验证。

不得分别修改OWL、SHACL和Rules导致定义不一致。

## 十二、完整工作流编排

使用LangGraph或者兼容的现有工作流机制实现两个核心子图。

### 12.1 本体识别子图

Document Processing
→ Candidate Identification
→ Candidate Pool
→ Semantic Disambiguation
→ Concept Generalization
→ Semantic Organization
→ Hyperedge Organization
→ Coverage Check
→ Targeted Re-identification（按需）。

### 12.2 本体构建子图

Concept Definition
→ Hyperedge Type Definition
→ Axiom Construction
→ Constraint Construction
→ Ontology IR
→ IR Validation
→ OWL / SHACL / Rules Compilation
→ Ontology Validation
→ Local Repair（按需）
→ Ontology Output。

### 12.3 工作流状态

统一OntologyBuildState，包含：

- document_id
- run_id
- document_path
- user_scope
- processed_document
- domain_profile
- document_chunks
- evidence_index
- candidate_pool
- normalized_concepts
- concept_hierarchy
- semantic_network
- normalized_hyperedge_candidates
- ontology_ir
- validation_issues
- repair_history
- retry_counts
- output_files
- execution_status
- token_usage

状态尽量采用可序列化结构。

支持阶段结果持久化、失败恢复及指定模块重新执行。

同一文档、模型、Prompt及规范版本发生变化时，应明确缓存失效机制。

工作流具有明确终止条件。

不允许无限重试。

## 十三、大模型调用及性能控制

### 13.1 大模型任务划分

整个系统使用统一LLMClient。

主要定义以下任务：

1. 文档全局理解。
2. 七要素及超边候选识别。
3. 候选概念消歧。
4. 概念归纳及层级组织。
5. 专业本体及超边类型构建。
6. 语义审查及局部修正。

上述任务可以使用同一个模型服务和不同Prompt。

不需要分别开发多个Agent。

### 13.2 API配置

模型名称、Base URL、API Key、超时时间和并发数量通过环境变量或配置文件管理。

提供.env.example，但不得写入真实API Key。

复用已有LLMClient。

支持模型供应商替换。

支持结构化输出及JSON Schema校验。

如果供应商不支持原生结构化输出，则使用JSON输出及有限校验重试。

### 13.3 Token控制

避免每次调用传入完整候选本体池。

采用：

- 固定规范上下文复用。
- 文档分块。
- 相关候选概念检索。
- 相似概念分批比较。
- 分组本体构建。
- 仅传入必要证据。
- 局部错误修正。
- 中间结果缓存。

对于大规模文档，不能默认全局候选概念一次性放入模型上下文。

需要支持分批处理及全局汇总。

记录实际Token使用量。

无法获得准确Token时明确标记为估算。

## 十四、对外接口及运行入口

### 14.1 Python统一接口

提供完整本体构建入口，例如：

`build_ontology(file_path, user_scope=None, config=None)`

支持从文档直接构建本体。

另外支持：

- 只执行文档处理。
- 只执行本体识别。
- 从候选结果执行信息组织。
- 从组织结果执行本体构建。
- 从Ontology IR重新编译。
- 对已有本体重新验证。
- 恢复失败任务。

### 14.2 命令行接口

提供CLI，至少支持：

- 从文档完整构建本体。
- 指定运行阶段。
- 指定文档及业务范围。
- 指定模型配置。
- 加载历史中间结果。
- 重新编译。
- 重新验证。
- 查看构建报告。

真实LLM模式与Mock模式必须显式区分。

### 14.3 FastAPI服务

在核心链路验证通过后提供最小化服务接口。

至少支持：

- POST /ontology/build
- GET /ontology/tasks/{task_id}
- GET /ontology/tasks/{task_id}/report
- GET /ontology/tasks/{task_id}/files
- GET /ontology/{ontology_id}/concepts
- GET /ontology/{ontology_id}/hyperedge-types
- POST /ontology/{ontology_id}/validate

提供任务状态、阶段进度和错误信息。

限制上传文件大小及文件类型。

上传文件、任务输出目录及API密钥必须隔离管理。

防止非法文件路径访问。

当前不开发复杂前端。

## 十五、建议项目目录结构

在保留已有目录的基础上进行扩展。

```text
industrial_ontology/

    config/
        seven_elements.yaml
        semantic_boundaries.yaml
        hyperedge_spec.yaml
        model_config.yaml
        constraint_templates.yaml

    schemas/
        common.py
        seven_elements.py
        hyperedge.py
        document.py
        candidate.py
        semantic_link.py
        hyperedge_candidate.py
        organization.py
        concept.py
        constraint.py
        ontology_ir.py
        validation.py

    document/
        parser.py
        analyzer.py
        chunker.py
        evidence_index.py
        pipeline.py

    identification/
        identifier.py
        candidate_pool.py
        evidence_validator.py
        pipeline.py

    organization/
        normalizer.py
        similarity.py
        disambiguator.py
        concept_generalizer.py
        hierarchy_builder.py
        semantic_network.py
        hyperedge_organizer.py
        reference_resolver.py
        pipeline.py

    construction/
        concept_builder.py
        hyperedge_builder.py
        axiom_builder.py
        constraint_builder.py
        concept_registry.py
        ir_builder.py
        pipeline.py

    compiler/
        owl_compiler.py
        attribute_compiler.py
        hyperedge_compiler.py
        shacl_compiler.py
        rule_compiler.py
        pipeline.py

    validation/
        ir_validator.py
        evidence_validator.py
        owl_validator.py
        shacl_validator.py
        hyperedge_validator.py
        rule_validator.py
        semantic_validator.py
        coverage_validator.py
        repair.py
        pipeline.py

    services/
        specification_loader.py
        llm_client.py
        embedding_client.py
        ontology_service.py

    prompts/
        document_understanding.md
        deprecated/ontology_identification.md
        concept_disambiguation.md
        concept_generalization.md
        ontology_construction.md
        hyperedge_construction.md
        semantic_review.md
        ontology_repair.md

    workflow/
        state.py
        identification_graph.py
        construction_graph.py
        graph.py

    api/
        main.py
        routers/

    tests/
        unit/
        integration/
        fixtures/

    outputs/
    main.py
    README.md
    requirements.txt
    requirements-dev.txt
    .env.example
```

该目录仅作为模块划分参考，不要求为了匹配目录而重构已有可用代码。

## 十六、跨行业测试方案

### 16.1 测试领域

至少准备四种具有不同业务语义的工业文档。

**汽车热管理**

重点验证设备、技术参数、控制规则、工况状态及控制超边。

**机械加工**

重点验证加工设备、刀具、工件、工艺行动、参数及加工超边。

**汽车外形设计或装配检测**

重点验证部件、设计尺寸、间隙、公差、检测规则及多对象检测超边。

**化工生产或设备维修**

重点验证过程状态、异常事件、控制条件、维修行动及复杂规则。

已有液压站维修样例应继续复用。

如果没有真实工业文档，可以构造合成样例，但必须明确标记，不能声称完成真实工业资料验证。

### 16.2 测试类型

单元测试用于检查：

- 数据模型。
- 配置加载。
- 候选概念结构。
- 引用管理。
- 条件表达。
- 超边角色。
- 编译器。
- 验证器。

集成测试用于检查：

- 文档到候选本体。
- 候选本体到语义组织结果。
- 语义组织结果到Ontology IR。
- Ontology IR到形式化文件。
- 形式化文件到验证结果。
- 从原始文档到最终本体输出。

真实LLM测试用于检查：

- 概念识别正确性。
- 七要素分类准确性。
- 概念粒度合理性。
- 概念消歧正确性。
- 超边构建合理性。
- 业务语义完整性。
- 来源证据准确性。

Mock测试不能证明实际语义识别准确率。

### 16.3 质量指标

建立以下可统计指标：

| 指标 | 计算或检查方式 |
|---|---|
| 文档处理覆盖率 | 已处理有效块数 / 有效块总数 |
| 本体识别覆盖率 | 成功识别的有效Chunk数 / 待识别Chunk数 |
| 概念正确率 | 人工确认正确概念数 / 已审核概念数 |
| 概念召回率 | 对照人工标注的目标概念清单 |
| 七要素分类准确率 | 对照人工标注分类 |
| 证据有效率 | 可准确回查证据数 / 全部证据数 |
| 概念引用有效率 | 合法引用数 / 全部引用数 |
| 超边正确率 | 人工确认合理超边数 / 已审核超边数 |
| 超边语义完整率 | 对照人工标注的角色、参数及条件 |
| OWL一致性 | 推理机实际验证 |
| SHACL约束有效性 | 正反样例验证结果 |
| Token消耗 | 实际API调用记录 |
| 构建耗时 | 各阶段执行时间 |

没有人工标注基准时，不得直接输出虚假的准确率、召回率或完整率。

可以先输出实际处理数量及待审核统计。

## 十七、项目开发执行顺序

下表保留完整实施顺序。项目现有代码覆盖从文档输入到待审核本体输出的初版链路，已验证项和待补项见独立验证报告。继续开发时按本顺序为未完成条目添加实现和验收。

1. 检查现有项目并运行全量基线测试。当前全量基线为 64 项。
2. 确定候选概念、专业概念和Ontology IR之间的数据契约。
3. 实现七要素候选本体识别。
4. 实现超边候选及候选语义关联识别。
5. 实现全文识别、候选池和证据校验。
6. 实现术语消歧及概念归一。
7. 实现概念归纳、类层级及跨要素语义关联。
8. 实现超边角色及超边类型归纳。
9. 实现七要素专业本体定义。
10. 实现超边类型及约束构建。
11. 实现Ontology IR及概念注册表。
12. 实现OWL编译器。
13. 实现SHACL及超边约束编译器。
14. 实现结构化业务规则编译器。
15. 实现OWL逻辑验证。
16. 实现SHACL正反测试。
17. 实现超边整边核验、关联检索及完整返回。
18. 实现业务规则验证。
19. 实现语义审查、覆盖检查及局部修正。
20. 实现完整工作流编排。
21. 实现本体输出及版本管理。
22. 实现CLI及最小FastAPI接口。
23. 执行跨行业端到端测试。
24. 完善README、配置说明及测试报告。

每完成一个模块，必须运行对应测试及必要的回归测试。

在用户授权连续开发的范围内，模块测试通过后继续下一模块。当次任务指定阶段或停止点时，按指定范围交付。

但涉及七要素基础规范修改、关键专业语义裁决或不可逆操作时，不得擅自决定，应记录为待确认问题。

对于未解决的专业语义问题，允许继续开发不受影响的模块，并保留草稿状态。

## 十八、最终验收标准

最终需要实现以下能力：

1. 用户上传工业文档后能够自动完成整条本体构建链路。
2. 能够根据不同工业领域文档动态识别专业概念。
3. 原有七要素56个字段保持不变。
4. 能够识别并构建跨七要素复杂超边。
5. 能够区分概念、实例、属性值及业务规范。
6. 能够实现术语消歧、概念归纳及类层级构建。
7. 能够生成具有明确来源的专业本体定义。
8. 能够生成统一Ontology IR。
9. 能够自动编译OWL、SHACL及Rules。
10. 能够检查OWL逻辑一致性及不可满足类。
11. 能够使用SHACL核验合法与不合法实例。
12. 能够完整表示、核验、检索和返回超边。
13. 能够保存全部来源证据及候选映射。
14. 能够对失败阶段执行局部修正及恢复。
15. 能够提供真实的执行报告及质量统计。
16. 能够通过CLI和API运行。
17. 原有测试和新增测试均通过实际执行。
18. 至少完成四种工业场景的测试，并区分真实资料与合成样例。
19. 具备真实LLM配置时，完成真实大模型端到端测试。
20. 最终本体文件可以被相应工具读取及验证。

## 十九、最终交付要求

不要只输出设计方案、伪代码或项目目录。

直接在现有项目中实现代码。

复用已实现的第一至第三阶段；变更既有数据契约时保留兼容路径，并记录理由。

按上述顺序逐模块实现、测试、集成。

每个模块完成后更新开发记录，包含：

- 新增或修改文件。
- 模块实现内容。
- 输入输出接口。
- 实际测试命令。
- 测试结果。
- 当前限制及待解决问题。

整个项目完成后提供：

1. 完整项目代码。
2. Python依赖及环境配置说明。
3. LLM及Embedding API配置说明。
4. 一键运行命令。
5. 完整README。
6. 全量pytest测试结果。
7. 跨行业测试样例。
8. 本体识别及信息组织结果。
9. 七要素专业本体定义。
10. 超边类型定义。
11. Ontology IR。
12. OWL及SHACL文件。
13. 业务规则文件。
14. 超边完整检索示例。
15. 本体验证报告。
16. 当前实际存在的问题及未实现能力。

如果缺少真实模型API、OWL推理机或真实工业文档，应明确说明受影响的验证项目，不得伪造运行结果。

允许先使用Mock验证程序链路，但真实模型语义验证必须单独执行和记录。

后续编码以本文件为入口。涉及基础规范、关键语义裁决或接口调整的决定，应同步写入开发记录，并补充相应测试。

## 2026-12-15 第三组轻量本体类型候选

- 第三组模型响应中的 State、Event、Action、Rule 候选仅含 `element_type`、`name`、`definition`、`evidence`。程序逐条验证四字段和原文证据，再生成内部 `candidate_id`、`identification_basis` 及最小 `semantic_details.kind`，沿用既有 `IdentificationResult` 输出契约。56 个实例字段和 `identification/evidence_validator.py` 的数值规则未修改。
- `OtherElementsResponse` 使用轻量候选 JSON Schema 指导模型输出，先容纳原始条目，再逐条运行 Pydantic 与文档校验。可选的超边、复用和未解析引用也逐条校验。失败项按原 `section/index` 进入 `OtherElementsRepairResponse`，已通过项立即保留；明确无支持的条目可带原因删除，剩余错误使块标记为 `partial`。修复提示词位于 `prompts/staged_other_repair.md`。
- 新候选只承担类型发现。类型内的具体数值、条件、执行者等不从实例自动推广为本体硬约束；超边仍要求原有候选模型和原文引用。早期第三组检查点因提示词及 Schema 指纹改变需新建识别运行。旧单次识别兼容入口未改变。
- 机器输出 Schema 字符数从 16,391 缩至 1,541。使用已保存的真实 `test.docx` 解析、分块和历史领域概况，离线 Mock 覆盖 4 块，13 次请求，其中 1 次仅修复错误条目，得到行动类型「油泥软化」与规则类型「模型间恒温要求」，证据均回查到 `b00011`。该结果只说明程序链路与证据校验，不能证明真实模型的概念准确率或速度。结果保存在 `outputs/doc-fdd28025d32c9225be47cd32e3aa0b1e67a8933a9c52c6a7f9a16ba5fa1b9aa6/run-1874df1ec06b4072b5b872ca717a2e19/identification/run-a1388e7d314f402c9e424faaf1942cf0/`。
- 定向测试 `tests/test_staged_extraction.py tests/test_prompt_loader.py` 为 7 通过。设置原规范 DOCX 后全量 pytest 为 100 通过、1 跳过、1 失败；失败是缺少 ROBOT/HermiT 的已有 OWL 2 DL 发布测试。详见 `docs/validation-report.md`。

## 2026-12-16 宽泛类型与关系谓词优化

- 实体、属性、关系提示词改为从上传文档归纳宽泛类别，关系名称只表示谓词。模型在这三组可输出 `source_terms`，每个原文术语携带逐字证据。程序拒绝把当前已接受实体名称拼进关系类别，要求模型补判。第三组保留四字段轻量响应。
- `OntologyCandidate.source_terms` 与 `OntologyIR.terminology_mappings` 是候选与发布辅助数据，不属于七要素 56 个实例字段。术语映射单独导出 `terminology_mappings.json`；它不是同义词、类层级或知识实例。IR 校验映射目标存在，原文引文仍由既有证据索引回查。历史结果缺少该字段时按空列表加载。
- 使用 `test.docx` 已保存的真实解析和历史领域概况进行离线 Mock 验证。4 个分块全部完成，8 个草稿类型为场所、材料、设备、产品、温度、使用、软化、温控要求。原文“油泥”“烤箱”“模型间”等保留为带证据的术语映射，没有成为独立 OWL 类。该结果由 Mock 提供语义，不代表真实模型会自动达到同样粒度。输出在 `outputs/coarse-local-validation/test-docx-ontology/`。
- 定向测试 `tests/test_staged_extraction.py` 8 项通过。全量回归 102 通过、1 跳过、1 失败；失败仍是环境缺少 ROBOT/HermiT 的已有 OWL 2 DL 测试。真实模型准确率、Token 与耗时需要另行对照。当前确定性关系名称检查只覆盖名称包含已接受实体名的明显完整陈述，其余粒度问题仍由提示词和人工审核处理。

### 本体类型关联及产物

组织阶段复用已归并的属性归属、关系端点及其他已有语义引用，再用 `prompts/concept_link_supplement.md` 补行动和规则的关联。模型使用当前块证据和已归并概念 ID。程序逐项验证角色和端点类别、原文引文、所在块的证据编号。请求受组织阶段上下文预算限制，超限和失败均写入组织报告。

`semantic_network.json` 和 `ontology_ir.json` 增加 `concept_links`，构建目录另有 `concept_links.json`。每条边记录起点、终点、关联类型、可选角色、范围、证据、推导方式和审核状态。历史组织产物可从现有语义引用恢复已知关联，历史 IR 可以继续加载。56 个实例字段沿用原规范。新关联保留为待审核的类型语义，业务规则和形式化约束仍通过各自的审核路径处理。

本地复用了 `test.docx` 的保存结果，用一次 Mock 关联请求补齐四条边，连同三条已有边共输出七条关联。pytest 全量结果为 102 通过、1 跳过、1 失败。详见[验证报告](validation-report.md)。

## 2026-12-16 文档级实体大类目录

- 在分块识别前从标题、章节及均匀采样的原文块提出文档专属实体大类。样本最多 32 块、12,000 字符，目录最多 32 类，均为预算上限，可返回空目录。目录证据必须逐字出现在采样原文中。
- 分块实体通过目录 ID 引用大类，原文术语及证据保存在 source_terms。组织阶段按目录 ID 归并，未匹配项按每批 16 条对目录复判，避免实体候选两两消歧。目录以外的类型保留待审核，IR 中标记 entity_catalog_status=unmapped，不编译为 OWL 类。已确认公理及强制约束不得引用未归类实体。
- 目录保存在识别目录 entity_catalog.json，单独记录调用次数及可用 Token 用量。目录失败时记录 warning，实体进入待审核状态。其他六类沿用原有消歧及上位归纳路径。历史无目录产物保持兼容。
- 目录采样无法保证覆盖所有专业章节，分块仍遍历全文。新类别需后续人工审核目录归属。真实模型准确率和耗时需实测。

## 七要素类型目录与默认草稿流程

- 一次全局请求建立七要素目录，从文档证据归纳可复用类型。原目录文件沿用 `entity_catalog.json` 路径，条目通过 `element_type` 区分，旧条目读取为实体。目录样本按全文位置取样，每个要素最多预留 8 个目录项，分块仍覆盖全文。
- 分块仅接收当前要素的目录摘录。实体使用目录 ID 或规范名称匹配，其余要素使用同要素规范名称匹配并复用定义。第三组模型输出仍是类别、名称、定义和原文证据四项。未匹配的候选继续留在 IR。已有目录的要素中，未归类的候选推迟编译，并由 `deferred_concepts` 报告。没有目录项的非实体要素使用带证据的分块候选，允许为空。
- 默认构建只做目录归并和确定性去重，复用证据、上游提供的层级和类型关联。它关闭 BGE-M3 召回、模型消歧、目录补判、关联补齐、自动上位归纳和专业定义润色。CLI 的 `--semantic-review` 提供精修入口。原始约束、校验和编译仍由既有模块处理。
- 类型粒度由目录指令和分块规则共同控制。目录是文档抽样，可能漏掉新类型。确认目录合适与否仍需真实模型运行和专业审阅。规则条件、阈值等保存在证据中，56 个实例字段和超边数据契约沿用原规范。

## 实体上位类别与 TTL 类树

- 文档目录响应通过 `entity_classes[].object_class` 单独提交实体大类，其余六要素继续使用 `categories`。实体名表达对象本身的类别，工序、用途、位置和型号留在定义背景或原文证据。程序保留逐字证据，过滤复合类别名称并汇总同名实体的证据。已有目录文件和 IR 仍可读取，新识别协议需从新运行生成。
- 编译输出使用 `industrial:Entity` 作为实体类树的根。已进入 TTL、且无已确认实体父类的概念通过 `rdfs:subClassOf` 连接到该根。有已确认实体父类的概念沿用其层级。目录根属于编译词汇，业务类 ID 和七要素分类规则沿用原约定。

## 实例抽取验证原型

`instance_extraction` 提供独立入口，复用文档解析和来源证据索引，以领域 IR 和七要素配置指导模型输出记录。命令为 `.venv/bin/python -m instance_extraction 文档路径 ontology_ir.json路径`。输出保存在独立文档运行目录，包括 instances.json、pending_records.json 和 validation_report.json。本原型当前只验证基础字段、类型引用和块内证据，跨块实体归并、复杂字段语义及 RDF/SHACL 检验仍待实现。

实例抽取命令启动时读取项目根目录 `.env` 中的 `ONTOLOGY_LLM_*` 设置，已导出的环境变量优先。支持普通赋值、引号、行尾注释和 export，复杂 Bash 变量展开使用启动前已导出的环境变量。

## 空实体目录修正

组织阶段根据有效目录内容判断目录是否启用，只有包含实体目录项时才将实体候选按目录标记。实例抽取入口在没有可用实体类型时明确报错。七要素三层目录和使用已有分块结果补建目录仍待实现，空目录回退候选可能较细，需要审核。

## 三层目录开发进度

目录响应和存储模型支持在七要素粗类下记录一层有证据的中类，并校验父类存在、同要素及层级深度。目录提示词要求按文档归纳子类。目录到 IR、TTL 的完整层级编译及空目录补建尚待完成，当前不能将此进度视作三层本体功能交付。

## 目录补建及层级接线进度

组织阶段在已有目录为空且配置模型时，使用已验证候选及原文证据请求补建目录。目录项可进入组织结果，粗类及中类的父子关系写入待审核层级。该功能尚未完成真实文档端到端验收，候选向补建目录的映射与待审核层级在 TTL 中的呈现仍需完成。
