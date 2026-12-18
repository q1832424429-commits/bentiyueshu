# 工业本体项目验证报告

## 2026-12-07 基线与第四阶段 本体信息组织

- 原有验收基线为 54 项 pytest，包含原始 DOCX 与 56 字段的对照。
- 第四阶段新增 `schemas/organization.py`、`organization/pipeline.py`、消歧 Prompt 与 `tests/test_organization.py`。接口为 `organize_document(processed, identification, client)`，可用 `write_organization()` 导出七份产物。
- 运行 `ONTOLOGY_SPEC_DOCX=<原始规范文档> python -m pytest -q -p no:cacheprovider`，共 **56 项通过**。
- 已核验词法降级、同名异义、基于模型判断的草稿合并、嵌套引用重映射及继承循环处理。消歧使用 Mock，真实模型和 Embedding 服务未测试。

## 第五至八阶段 专业草稿、IR、编译与验证

- 新增 `schemas/ontology_ir.py`、`construction/pipeline.py`、`compiler/pipeline.py`、`schemas/validation.py` 和 `validation/`。正式约束经审核状态门控，观察到的角色和参数保留为待审草稿。
- 全量 pytest **58 项通过**。RDFLib 实际读写 OWL Turtle。pySHACL 对一个合法整边、一个错误参数归属及一个角色缺失样例得到预期结果，且三次均命中目标。空图被报告为未命中，不计为有效验收。
- SPARQL 从参与节点检索整边，程序回读角色、参数、条件和限定信息。规则解释器验证边界值、例外、缺失值与单位不匹配。
- 当前环境未发现 ROBOT、Java 或真实 LLM 配置。OWL 逻辑一致性、不可满足类与真实模型专业准确率均为未验证。模型判断与实例样例是合成或 Mock 输入。

## 2026-12-07 第九阶段及端到端复验

本轮最终命令使用 Python 3.12、环境变量 `ONTOLOGY_SPEC_DOCX` 指向原始规范，并设置 `ONTOLOGY_ROBOT=/tmp/ontology-reasoner/robot` 实际启用临时安装的 ROBOT 1.9.11 / OpenJDK 21。 Python 验证使用已有虚拟环境和临时依赖目录。新环境可先安装项目依赖。

```bash
python -m pip install -r requirements-dev.txt
ONTOLOGY_SPEC_DOCX=/path/to/original.docx ONTOLOGY_ROBOT=/path/to/robot \
    python -m pytest -q -p no:cacheprovider
```

**64 项全部通过，包含原有 54 项，无跳过。** 测试执行耗时 7.13 秒。原有 Turtle 示例和七要素字段配置均保留。临时推理工具在本机安装供验证使用，其他环境可指向自己的 ROBOT 可执行文件。

| 开发文档节次 | 本轮交付与验证 |
| --- | --- |
| 第一至四节 目标、继承、架构、语义原则 | 保留现有基础配置与 56 字段对照。新增 NetworkX、RDFLib、pySHACL 和 FastAPI 依赖。组织、构建、编译与验证职责独立。 |
| 第五节 候选识别 | 全量回归通过。保留候选 ID、证据、检查点、模型模式和失败记录。 |
| 第六节 信息组织 | 新增术语归一、同类召回、基于模型判断的草稿映射、层级循环检查、跨要素重映射、超边类型草稿分组和待解析引用。通过组织模块测试。 |
| 第七节 专业本体定义 | 形成带证据的专业概念和超边类型草稿。模型建议经过引用校验，单例观察值未自动成为角色基数或强制约束。 |
| 第八节 Ontology IR | 生成带类型及来源的 IR、概念注册表、公理、约束、业务规则和候选映射。旧候选 ID 有可靠映射时可局部修正，未知引用保留为错误。 |
| 第九节 形式化编译 | 实测生成并回读 OWL Turtle、SHACL 和 Rules。支持基础记录约束、已确认的范围与角色约束，以及受控的简单条件必填约束。未审核或无法安全形式化的约束根据编译报告保留。 |
| 第十节 本体验证及修正 | ROBOT 实际验证 OWL 2 DL profile，HermiT 实际推理并拒绝不可满足类反例。pySHACL 实际验证正反例及空验证。验证超边 SPARQL 回查、规则三值逻辑和修正审计。 |
| 第十一节 本体管理 | 输出隔离运行目录、版本、Prompt 摘要、发布前验证状态、证据及审计记录。样例状态为部分完成的待审草稿。 |
| 第十二节 工作流 | 固定 Python 工作流串接已有阶段，落盘 `workflow_state.json`；支持从预处理、候选或组织结果接续，原候选识别的断点续跑保持可用。 |
| 第十三节 模型与性能 | 复用 LLMClient，新增可选 Embedding API，未配置时使用词法召回。结构化校验、局部输入及分批比较已覆盖。真实供应商未测。 |
| 第十四节 接口 | Python、CLI 和 FastAPI 已接通。API 测试覆盖上传限制、作业轮询、报告、下载、概念、超边类型及重新验证。 |
| 第十五节 目录 | 在现有布局中新增 `organization/`、`construction/`、`compiler/`、`validation/`、`workflow/`、`api/` 与相应数据模型。 |
| 第十六节 跨行业测试 | 汽车热管理、机械加工、装配检测、液压站设备维修四类合成文本均通过完整工作流测试，语义措辞由 Mock 提供。 |
| 第十七至十九节 顺序、验收和交付 | 按模块推进并复跑全量回归。交付代码、样例 JSON 与 Turtle、整边回查和本报告。真实资料语义验收、疑义审核与正式发布仍待完成。 |

### 已保存的产物

- [汽车热管理构建报告](../outputs/doc-eb86f69219b3ce2819efb49c1997ba06e0650f41efb96120e81d00094431b614/run-c2c55b3792564dd3895edb3175a3f593/identification/run-5de84cecbde143e0b9b7e72c48f99aae/builds/build-2ce1044a9b01471490dd6400748c1713/build_report.json)含 9 个概念和 1 种超边。OWL 2 DL profile 和 HermiT 推理通过，1 条 SHACL 正例通过，2 条反例按预期被拒绝。验证样例均命中目标节点。
- [汽车热管理整边检索结果](../outputs/doc-eb86f69219b3ce2819efb49c1997ba06e0650f41efb96120e81d00094431b614/run-c2c55b3792564dd3895edb3175a3f593/identification/run-5de84cecbde143e0b9b7e72c48f99aae/builds/build-2ce1044a9b01471490dd6400748c1713/validation/hyperedge_lookup.json)由参与节点回查到整边，包含角色、归属参数、限定条件和原文来源。
- [液压站设备维修构建报告](../outputs/doc-2d14d96a0f6a14f82a5cb4b09ba05a6e1689b402c3055b9681a012e225c59c90/run-e30b6fc16183479d920298226a5bd9ea/identification/run-8a3257dcee3c49bc87d68502522d79fd/builds/build-cede041c57d84bdc9787f577a7eb2228/build_report.json)含 6 个概念，保留 1 个待确认引用。OWL 2 DL profile 和 HermiT 推理通过，领域 SHACL 样例待补。

### 尚待验收

- 当前环境缺少真实 LLM 和 Embedding 配置。真实工业资料的端到端语义质量、提取准确率、跨文档泛化及人工审核未执行。
- 专业构建器保留定义与证据，关系特征、角色基数、条件及专业约束以显式确认的 IR 声明为准。复杂规则和超出已支持逻辑的条件需补充专业结构，测试样例未穷尽每种约束组合。
- 工作流具备按阶段续接与可靠映射修正。针对专业语义冲突的全面自动修复、持久 API 队列、正式发布审核以及部署验收仍待实现或确认。

## 2026-12-08 本地 Hugging Face BGE-M3 验证

- CLI 和 FastAPI 共享 Embedding 配置。使用 `huggingface` 时通过 `FlagEmbedding` 同时生成稠密向量和稀疏词项权重。两种向量为同要素候选排序提供相似度分数。
- `bash -n .env.example` 通过。沿用原始 DOCX、ROBOT 及 HermiT 配置运行 `python -m pytest -q -p no:cacheprovider`，**67 项通过**。新增测试覆盖本地后端初始化、模型复用、稀疏召回、无效向量降级及兼容 HTTP 配置。现有 FastAPI 测试验证了两种召回模式会写入报告。
- 使用 BAAI 官方权重、FlagEmbedding 1.4.2 和 CPU 版 PyTorch 2.8.0，启用 `HF_HUB_OFFLINE=1` 实测两条中文文本。每条产生 1024 维稠密向量及 10 个稀疏词项。用同一模型对已有汽车热管理样例的 9 个候选执行组织，报告 `embedding_modes` 为 `["dense", "sparse"]`，无召回降级。
- 本轮实际运行了本地 Embedding。真实对话 LLM 及其专业语义判断质量仍待验收。

## 2026-12-08 实际对话模型配置联调

- 使用项目 `.env` 加载的对话模型配置完成结构化 API 探测，成功返回预期 JSON。服务商报告用量 65 个 Token。
- 项目 `.env` 当时未启用 Embedding。本次联调从临时目录加载已下载的官方 BGE-M3 权重，在 CPU 离线模式下对两条中文短语分别生成 1024 维稠密向量和 4、5 个稀疏词项。
- 真实对话模型与本地 BGE-M3 组合跑通一份冷却回路合成文本。识别覆盖 1/1 个分块，识别出 7 个带原文证据的候选，构建得到 8 个本体概念，组织阶段使用稠密和稀疏召回。IR、证据回查、OWL 2 DL profile 和 HermiT 推理通过。运行状态为部分验证，当前样例的 SHACL 正反例、业务规则样例及人工审核仍待补充。[本次构建报告](../outputs/doc-c93c17ff62e8861987b9b3002a9e986815a2a1be1475d1b784a8ef0ea7934b08/run-10281436f2944aa6b3eccb651fa95248/identification/run-bebb7c9eb8a64e5982fee4115ba57fe1/builds/build-415f84205ebe42fbbe25128225dc96fe/build_report.json)

## 装配间隙样例的类型定义复核

原版 OWL 把 `0.20 mm` 观测值混入「装配间隙」和「记录装配间隙测量值」的类定义注释。重导出时过滤显式标记的单次观测子句，在 OWL 中标注审核状态，并保留原文证据和待审的 `> 0.30 mm` 复检规则。重导出的 OWL 2 DL profile、HermiT 和实体来源字段 SHACL 正反例均通过。全量 pytest **68 项通过**。关系端点、属性适用类型和其余专业语义仍需审核。[重导出验证报告](../outputs/doc-9d667f7f40b2f1325f697c89dfe7c69f302d18b534c1432334d930069fe463b1/run-31dda69ca5d74f6cb81598c659b8006a/identification/run-e09336e83bbc44a2a71419176ae9789f/builds/type-export-59a488b43cbe/validation_report.json)

## uv 隔离环境与一行启动

- 通过 `uv venv` 和 `uv pip` 建立项目专用环境，`uv pip check --python .venv/bin/python` 核查 83 个依赖包。项目环境使用本地官方 BGE-M3 权重实际生成了 1024 维稠密向量和稀疏词项。
- `bash -n run.sh` 和 `./run.sh --help` 通过。实测从项目目录之外调用时，包含空格的文档路径会原样交给构建脚本。用原有验证环境复跑全量 pytest，68 项通过。本次启动验证使用帮助和输入检查，构建未调用对话模型。

## 2026-12-08 识别与消歧性能优化

### 保存样例回放

使用 `1.docx` 已保存的 11 个分块和原始模型响应做离线回放。原运行记录 18 次逐块识别尝试，6 块通过，5 块失败，留下 76 个候选。按新旧请求的同一估算器比较，11 块首轮总输入从 166,199 降至 74,304 估算 Token，减少约 55%；固定识别提示从 9,577 降至 2,684 估算 Token。早期优化版回放旧响应时保留了 1 个失败块中通过完整校验并具有有效引用的结果，总候选由 76 增至 96，覆盖仍标记为部分完成。重放未重新向模型发送用户文档。

用实际 Hugging Face BGE-M3 稠密及稀疏向量对原来的 76 个候选重跑召回。默认召回的 268 对保持一致。在默认 32,000 估算 Token 的总预算下，新实现把 268 对合成一次模拟请求，输入约 16,500 Token。模拟回复的 268 对均可从检查点重用，续跑 0 次消歧请求。以上只验证调用调度、预算和断点，专业判断仍以实际模型返回和人工核对为准。

### 合成样例接口验证

- 已配置模型接口对 3 对合成候选在一次批量请求中给出判断，3 对全部通过结构校验，约 3.3 秒。供应商报告 480 输入 Token 和 248 输出 Token。
- 首次候选识别接口探测暴露了较长的输出和格式错误，另一轮以 70 秒测试超时结束。当前网关的 `thinking: {"type":"disabled"}` 探测中，两次候选识别请求合计约 8.8 秒，包含一次局部修复，2 个候选通过校验。项目本地 `.env` 启用了该候选识别阶段开关，其他模型阶段使用供应商配置。
- 测试覆盖批量编号校验、超预算拆分、跳过已完成比较、恢复旧识别检查点、局部修复保留有效候选、证据编号精确回查，以及推理开关仅作用于候选识别。

### 续优化及完整构建验证

- 真实接口返回过扁平引用 Claim、只包含错误候选的旧式修复响应，以及未声明数据类型的条件比较。程序仅在引用与当前候选严格匹配时转换扁平引用；局部修复保留原有正确条目；无法区分字符串字面量与概念引用时保留有原文证据的待形式化条件。保存的真实模型响应离线复核后，9 个候选均通过校验。对这些边界加入了确定性回归测试。
- 第一次从头运行合成文本时，识别部分保留 8 个候选，专业定义阶段保持供应商默认推理，180 秒限制内未完成。把已保存识别结果交给新的定义阶段独立推理开关后，`finish` 在限制内完成并生成本体产物。该次构建仍沿用部分识别检查点。
- 使用当前代码对合成文本从头执行 `timeout 150 ./run.sh /tmp/bentiyueshu-optimization-validation/sample.txt --output /tmp/bentiyueshu-optimization-validation/fresh-outputs --robot /tmp/ontology-reasoner/robot`，进程正常退出。真实模型的识别覆盖 **1/1 块**，经 **2 次识别请求**保留 **9 个候选**；本地 BGE-M3 完成稠密和稀疏召回，**5 对消歧在一次真实请求中完成**，最后得到 12 个草稿概念。[构建报告](/tmp/bentiyueshu-optimization-validation/fresh-outputs/doc-360f5a0c873765f6d8d6e848b252419db87f1d0976ab656e67a28f9e2ef1b015/run-5cf7e6c7b82e4f94bc0153d32b747166/identification/run-f31b871ac4394516b9a5e62c0f832c5d/builds/build-ba85f539bc2344108660e3b1569654e3/build_report.json)
- 构建生成 `ontology.ttl`、`shapes.ttl`、`rules.json` 和 `ontology_ir.json`。IR 结构、证据索引、OWL 2 DL profile 与 HermiT 推理通过。报告整体为 **partial**，因为 SHACL 正反例、专业语义人工审核和业务规则实例覆盖尚未验证。样本文本为合成材料，不能据此推断真实工业资料的概念准确率。
- 使用原始七要素 DOCX 和临时 ROBOT 工具运行 `ONTOLOGY_ROBOT=/tmp/ontology-reasoner/robot ONTOLOGY_SPEC_DOCX=<原始规范路径> PYTHONPATH=/tmp/ontology-build-deps:/tmp/ontology-doc-deps.fNV4bt /home/qinsilong/projects/kg-agent-platform-v1/.venv/bin/python -m pytest -q -p no:cacheprovider`，**78 项通过**。`bash -n run.sh`、`bash -n .env.example` 与 `./run.sh --help` 通过。Mock 断点/预算复核仍是 Mock，不能用来证明 268 对的真实模型语义判断速度。
- `1.docx` 只做了本地请求估算、保存响应回放和 BGE-M3 召回，尚未使用优化后的代码重新发起整份真实文档的完整模型构建。

## 2026-12-14 Instructor 分阶段候选识别

- 新运行通过 `schemas/extraction.py`、`services/instructor_client.py` 和 `identification/staged.py`，将一个分块分为实体、属性与关系、其余要素及超边三次抽取。API 和 CLI 复用 `identify_document()`，CLI 可用 `--workers` 调整并行块数。阶段结果转换为既有候选模型，经原文证据、候选引用和语义校验后才合并。
- 跨块归并以实体规范化名称、定义、范围、类型、上位概念一致为条件。同块同名仍可进入语义消歧。原候选与引文留在识别产物。旧运行清单与 2026-12-09 的实际识别清单离线对照一致，原协议仍用于这些运行的续跑。
- Mock HTTP 验证使用真实 Instructor 和 OpenAI SDK，覆盖并发、缺失证据补判、伪造引文阻断、保存已通过阶段、跨块同名合并和超边角色回写。未定位的可选引用保留为原文支持的待确认引用或不确定项。复杂条件先保留待形式化文本，仍需在后续审核中确认其逻辑。
- 业务提示词以每段 115–153 字符为主，并在有已接受概念时附加引用指导。Instructor 在 JSON 对象模式下仍会根据响应模型附带机器生成的 Schema。一个分块现有三个初次请求，整文档耗时和 Token 成本的变化须用同文档对照。
- 在项目 `.venv` 中使用 Instructor 1.18.0 和 OpenAI SDK 2.54.0，设置 `ONTOLOGY_SPEC_DOCX` 为原始规范文件并指向测试用 ROBOT，运行 `.venv/bin/python -B -m pytest -q -p no:cacheprovider`，**80 项通过**。`./run.sh --help` 显示 `--workers`，启动脚本和配置模板通过 Bash 语法检查。
- 配置的 DeepSeek 兼容网关使用合成供液短文验证候选识别。最终运行 **1/1 块通过**，三阶段各请求一次，保留 **9 个候选**。供应商记录三阶段分别为 1,695、2,400、7,452 输入 Token，合计 11,547。该短文的领域概况使用 Mock，候选抽取走真实接口。未重新运行 `1.docx`，也未对这份短文执行后续 OWL/SHACL 构建。[合成样例识别报告](/tmp/bentiyueshu-staged-compact-ok38bcjm/doc-39795f42d71f515cca10887c665776db7e41b0d5f371c6d46a941ecc6a7a03a2/run-14d0f374de1c4e47a3652c7775239477/identification/run-8dba41072fde4f91840d9016c3b6e28c/identification_report.json)

## 2026-12-14 七要素审核后 OWL 类型转换

- `compiler/modeling.py` 根据七要素和候选审核状态转换 OWL 类型。已确认属性和关系使用候选原 IRI，迁移旧 `property/…` 引用，保留审查状态、标签、定义和来源。属性层级、等价和互斥使用相应的 OWL 属性公理。属性若被用作类或 SHACL 目标类，编译前报告错误。
- `recompile` 从 IR 同步生成 OWL、SHACL 和规则。针对历史 Turtle，`prepare-release` 检查每个带七要素类型的候选是否已确认，再写入新 Turtle。提供 `--robot` 时验证 OWL 2 DL profile 和 HermiT 推理。此入口不变更文档或候选的审核结论。
- 合成样例验证七种声明、旧谓词迁移、原文来源保留和 SPARQL 查询，并用真实 ROBOT/HermiT 检查 OWL。IR 正反例覆盖迁移后的 SHACL 必填路径和条件 SPARQL。最新 `1.docx` 的草稿做了真实 CLI 审核门槛检查，221 个候选仍待确认，因此没有写出发布前文件。
- 使用项目 `.venv`、原始规范 DOCX 和测试用 ROBOT 运行 `.venv/bin/python -B -m pytest -q -p no:cacheprovider`，**82 项通过**。本阶段只做建模转换和本地验证，不需要调用模型。

## 2026-12-15 七要素最小离线验证

用真实 `1.docx` 在 2026-12-14 的已有结果做离线回放。15 条真实候选来自人工挑选的正反例，覆盖当次产物实际出现的六类。原产物没有事件候选，事件正反例来自合成测试。模型没有收到新请求。本轮增加了独立检查脚本、样本标签和测试，运行业务入口照常使用原流程。

| 类别 | 历史候选 | 通过初筛 | 送复核 |
|---|---:|---:|---:|
| 实体 | 148 | 137 | 11 |
| 属性 | 24 | 0 | 24 |
| 关系 | 15 | 0 | 15 |
| 状态 | 4 | 0 | 4 |
| 事件 | 0 | 0 | 0 |
| 行动 | 2 | 2 | 0 |
| 规则 | 4 | 2 | 2 |
| 合计 | 197 | 141 | 56 |

在挑选的样本中，9 条应复核，原型拦住 7 条，放过「捷达」和「LV包」。6 条有可用语义，原型保留 4 条，同时拦住了归属没有结构化的「设计师风格」和语义跨句的「以总布置为限制条件」。这组样本用于发现失败模式，不能估计全文精确率或召回率。原型对历史属性、关系的保留率为 0，不能作为生产入口的硬门槛。后续需允许短句间的连续证据，并区分名称出现、证据支持和业务范围判断。

历史消歧的 723 对中，有 231 对至少涉及一个待复核候选。这个数来自已保存的对比明细。把这些候选拿出历史比较只能说明可能减少无效比较，同时会损失应保留的语义。重新召回的对数、新方案的模型 Token 和端到端延时仍需单独测量。离线回放耗时约 0.28 秒，使用 0 个新模型 Token。

第 11 块的 `b00049` 有「油泥需要在烤箱中软化」和「模型间的温度应保持在恒温15~20℃」。历史模型回复已经提出温度属性、软化行动、恒温规则。用当前原文校验器分别回放，属性和软化行动通过，含「应保持」的恒温规则仍失败。既有强制数值校验依赖规范措辞模式，该模式漏认了「应保持」。历史属性批因候选引用未解析而整体失败，最后一轮其余要素批因数值规则检查失败而整体丢弃。优先修复逐项保留、逐项补判，并补测原文范围要求与实测数字的区分。

从项目根目录用 `.venv/bin/python -B -m evaluation.ontology_admission <识别运行目录> <对应构建的组织目录> evaluation/1.docx-admission-labels.json` 回放。机器可读明细位于 `outputs/admission-evaluation/1.docx-20261214-replay.json`。

- `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_ontology_admission.py`，15 项合成样例通过，覆盖七类及关系方向。
- 设置原始规范 DOCX 后全量 pytest 为 95 通过、1 跳过、1 失败。环境缺少 ROBOT/HermiT，已有发布测试的 OWL 2 DL 检查为 `unverified`，该测试中的 4 项 SHACL 正反例均通过。已有发布测试单独运行可复现相同的 OWL 断言失败。

## 2026-12-15 提示词外置与统一加载

- 新增 `services/prompt_loader.py`，从项目 `prompts/` 统一读取提示词。分阶段识别的共用指令、三项阶段指令和引用指令分别放在 `staged_*.md`。上位概念归纳指令放在 `concept_generalization.md`。已有的文档理解、概念消歧和专业定义文件也改由统一加载器读取。
- `ontology_identification.md` 和 `ontology_identification_format.md` 添加 DEPRECATED 标记。旧识别入口读取时去掉标记，保留历史请求内容。当前 `staged.py` 没有读取这两份文件。使用先前硬编码指令独立重建分阶段识别请求指纹，与外置后的指纹逐字相同。
- 定向执行 `tests/test_staged_extraction.py`、`tests/test_organization.py`、`tests/test_ontology_identifier.py`、`tests/test_document_analyzer.py`，28 项通过。使用已保存的真实 `1.docx` 识别运行清单回算，新加载器生成的分阶段提示词与原检查点指纹匹配。旧识别提示词读取后仍以原业务指令开头。
- 在项目 `.venv` 中设置原始七要素规范 DOCX 后全量执行 `pytest -q -p no:cacheprovider -rs`，95 项通过、1 项跳过、1 项失败。失败项仍为 `test_ir_recompile_uses_canonical_iri_for_owl_axioms_and_shacl` 的 OWL 2 DL 推理检查，该环境缺少 ROBOT/HermiT。SHACL 正反例通过。以上均为 Mock 或本地检查，本次没有真实模型 API 请求。

## 2026-12-15 提示词地图与请求记录

- `prompts/README.md` 记录活跃提示词、拼接顺序、各文件职责及历史文件位置。`ontology_identification*.md` 已移至 `prompts/deprecated/`，旧入口只经兼容加载器读取。当前 `staged.py` 对旧文件无直接或间接引用。
- `services/prompt_loader.py` 统一拼接分阶段提示词，保留原有相邻拼接和旧检查点指纹。请求前向标准错误输出 JSON，包含阶段、可用的分块 ID、提示词文件、实际消息字符数及参与的规范配置。Instructor 校验补判也逐次记录。日志不写入原文或 API 密钥。
- 定向运行提示词加载、分阶段识别、组织、文档分析和旧识别入口共 29 项通过。已保存的真实 `1.docx` 分阶段识别清单与当前提示词指纹匹配，历史入口读取后不含 DEPRECATED 标记。全量回归为 96 项通过、1 项跳过、1 项失败。失败的是已有发布测试中的 OWL 2 DL 推理断言，当前环境未配置 ROBOT/HermiT，和上一轮结果相同。本轮使用 Mock 验证请求日志及提示词组合，没有调用真实模型 API。

## 文档范围与本体候选准入

- 文档理解提示词根据上传文档的标题、目录、正文和表格判断行业、专业领域和业务范围。分阶段识别的三次请求都传入文档级 `ontology_scope` 与用户指定的 `user_scope`。提示词要求优先使用明确的用户范围，并根据原文判断全局样本未覆盖的章节。
- 七要素候选提示词要求提供可复用的类型语义和当前块证据。属性与关系补充归属及端点检查，状态、事件、行动和规则各有判据。具体对象、单次记录和测量值可作为类型证据。语义不明的条目进入 `uncertainties`，未定位的引用进入 `unresolved_references`。
- 通过 `test_uploaded_docx_passes_document_scope_and_keeps_candidate_evidence` 本地解析原始 `1.docx`，对 11 个分块执行 33 次 Mock 识别请求。模拟领域为汽车造型设计，范围为造型流程、工作环境、设备工具和模型制作。每次请求都收到 `ontology_scope`。模拟返回的模型间、造型模型、油泥、模型间温度、以材料制作和油泥软化全部通过结构与证据校验，引文均能回到 `b00049`。含「捷达」和「LV包」的段落也进入分块请求。Mock 用于验证请求组装和证据链，真实模型的误收率与漏收率尚未测量。
- 本轮数值规则校验器保留原实现。「应保持在恒温15~20℃」仍受已知规范措辞匹配限制。提示词调整更新识别指纹，使用新提示词时需要新建识别运行。
- 执行 `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_staged_extraction.py tests/test_document_analyzer.py tests/test_prompt_loader.py tests/test_ontology_identifier.py`，26 项通过。设置原始规范 DOCX 后全量回归为 97 通过、1 跳过、1 失败。失败项仍是缺少 ROBOT/HermiT 的已有 OWL 2 DL 发布测试。

## 2026-12-15 第三组轻量候选与逐项补判

- 实测 `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_staged_extraction.py tests/test_prompt_loader.py`：7 通过。Mock HTTP 测试覆盖四字段候选、超边角色引用、有效项保留、仅修复失败的 `section/index`、无依据条目删除及修复未成功时的部分结果。
- 实测 `ONTOLOGY_SPEC_DOCX=/home/qinsilong/.codex/attachments/6aa8eaa5-57f6-4f7f-8701-78673f00f49e/工业七要素通用本体字段及语义划分规范_V1.0修订版.docx .venv/bin/python -B -m pytest -q -p no:cacheprovider -rs`：100 通过、1 跳过、1 失败。失败的是既有 `test_ir_recompile_uses_canonical_iri_for_owl_axioms_and_shacl` 的 OWL 2 DL 检查；当前环境没有 ROBOT/HermiT。未因本次修改出现新的回归失败。
- 真实文档本地验证使用现存 `test.docx` 的解析结果及历史 API 生成的领域概况，识别调用使用离线 `httpx.MockTransport`。4 块全部 completed，13 次 Mock 请求，第 4 块先通过行动候选，错误规则引文只补判该项。最终保留 2 个轻量类型候选，证据来自原文块 `b00011`。结果路径：`outputs/doc-fdd28025d32c9225be47cd32e3aa0b1e67a8933a9c52c6a7f9a16ba5fa1b9aa6/run-1874df1ec06b4072b5b872ca717a2e19/identification/run-a1388e7d314f402c9e424faaf1942cf0/identification_results.json`。
- 此次未对真实模型发起新识别请求。第三组 Schema 由 16,391 字符降为 1,541 字符，但尚无同文档真实模型耗时、Token、准确率对照。可选超边仍按原完整模型逐项校验，轻量响应中的超边字段为开放对象；真实模型输出质量需要后续单独验证。数值规则校验器保持原样，轻量规则不会自动携带强制数值约束。

## 2026-12-16 宽泛类型和术语映射

- Mock HTTP 定向测试 `tests/test_staged_extraction.py`：8 通过。覆盖宽泛实体类、简短关系谓词、细术语到概念的独立映射、映射证据、原文细术语未建类，以及将带端点的关系名称补判成独立谓词。
- 设置原规范 DOCX 的全量 `.venv/bin/python -B -m pytest -q -p no:cacheprovider -rs`：102 通过、1 跳过、1 失败。失败仍为 `test_ir_recompile_uses_canonical_iri_for_owl_axioms_and_shacl` 在缺少 ROBOT/HermiT 时的 OWL 2 DL 检查。
- 对真实 `test.docx` 的已保存预处理结果执行离线 Mock 识别与 IR 编译：4/4 块通过，8 个宽泛草稿概念，6 条原文术语映射。输出 `outputs/coarse-local-validation/test-docx-ontology/ontology_ir.json`、`ontology.ttl`、`terminology_mappings.json`。本次没有新真实模型请求，没有把 Mock 的宽泛结果当作模型语义准确率。术语映射审核状态仍为 `pending`，数值阈值未编译为强制约束。

## 本体类型关联补齐

- 定向测试 `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_staged_extraction.py tests/test_organization.py tests/test_build_workflow.py` 共 15 通过。验证已有端点复用、有效项与无效项逐条处理、错误端点类型与伪造引文拒绝、历史组织产物恢复，以及 IR 和独立导出一致。
- 设置 `ONTOLOGY_SPEC_DOCX` 为原始七要素规范后，以 `.venv/bin/python -B -m pytest -q -p no:cacheprovider -rs` 执行全量回归，102 通过、1 跳过、1 失败。失败项为缺少 ROBOT/HermiT 时已有的 OWL 2 DL 测试。
- 使用此前 `test.docx` 的解析和离线候选结果运行 `finish_build()`。一次 Mock 关联请求产出四条新边，包含软化所用设备、作用对象，以及温控要求的适用对象、约束属性。结合三条已有边共导出七条，全部可回查原文，审核状态为 `pending`。本地编译产物位于 `build-400971f9228044628a3ee8efdb996b0c/ontology/`。本轮未请求真实模型，程序校验覆盖格式、端点类型和证据定位，专业关联准确性仍需样本审查。
- 机械加工合成文本的独立 Mock 工作流验证通过。产物包含「检查 → 作用对象 → 夹具」和「加工检查要求 → 结论要求 → 检查」，两条边均回查到原文「加工前必须检查夹具是否牢固。」

## 2026-12-16 文档级实体大类目录

- 定向测试覆盖目录证据、无效 ID、术语保留和批量归类。
- 对真实 test.docx 使用离线 Mock HTTP 模型完成识别及组织，4 块得到 4 个目录类型、17 条术语映射，实体两两判定 0 次。输出位于 outputs/entity-catalog-offline-validation/。模型回答由测试脚本提供，不能据此推断真实模型准确率或耗时。
- 全量回归结果见本节末尾记录。

## 七要素类型目录与默认草稿流程

- 定向 pytest 20 项通过。合成端到端样例覆盖七要素目录、跨块归并、细规则留在 IR、证据关联保留与生成 TTL。测试用会报错的模拟接口验证默认草稿阶段不调用模型或向量召回。
- 对真实 `test.docx` 重新解析并以离线 Mock 提供语义输出。4 块全部完成，目录调用 1 次，分块调用 12 次，组织阶段消歧和精修调用 0 次。TTL 有 9 个目录类型，保留 2 条已有类型关联。事件为空。细候选「烤箱通风要求」及引文保留在 IR 中，编译报告将其列入暂缓类型。产物位于 `outputs/seven-type-offline-validation/`。
- 全量回归为 106 通过、1 跳过、1 失败。失败为缺少 ROBOT/HermiT 时的已有 OWL 2 DL 发布测试。离线结果用于验证流程，真实 API 耗时和语义质量仍需实测。

## 实体上位类别与 TTL 类树

- 定向 pytest 19 通过、1 跳过。覆盖实体合并同名目录证据、拒绝组合式类别名、跨块引用同一大类，以及 TTL 中实际存在的实体分组边。设置原七要素 DOCX 后全量结果为 106 通过、1 跳过、1 失败。失败仍为缺少 ROBOT/HermiT 环境时的 OWL 2 DL 发布检查。
- 使用真实 `test.docx` 和离线 Mock，4 块通过。RDF 解析确认「实体」下有「场所」「工具」「材料」「设备」。彩色复印机和烤箱均映射到同一个设备大类并保留证据。产物位于 `outputs/entity-root-offline-validation/`。目录新提示的真实模型语义表现仍需实测。
- 单独检查此前真实识别运行 `run-b297c4b74c6144dcb0493f0fdb761b4c`。第 1、4 块通过，第 2、3 块部分通过。第 2 块的术语不在逐字引文中，第 3、4 块的属性数据类型误用裸字符串，这三处均已补正。第 2、3 块最终各两条可选复用建议未通过，缺少理由且证据给了裸编号；首次响应还误用目录 ID。第 4 块补判移除了全部 11 条无效复用建议。四块的其他有效结果已保留。

## 实例抽取验证原型

使用合成文本及 Mock 模型测试有效实体记录和伪造证据，1 项通过。设置原始规范后全量测试为 107 通过、1 跳过、1 失败，失败项为现有 OWL 2 DL 检查依赖 ROBOT/HermiT。尚未进行真实 API 验证。当前字段和值的语义校验、跨块归并和 SHACL 检查尚不完整。

实例抽取命令配置测试 2 项通过。清除进程内的三个必要变量后，从项目 .env 成功创建模型客户端，未请求外部 API。全量回归 108 通过、1 跳过、1 失败，失败仍为缺少 ROBOT/HermiT 的 OWL 2 DL 检查。

## 空实体目录修正

定向执行 `tests/test_entity_catalog.py tests/test_instance_extraction.py tests/test_organization.py`，9 项通过。三层目录、旧分块补建及真实文档下游抽取尚未验证。

## 三层目录开发进度

目录模型调整后运行 tests/test_entity_catalog.py，4 项通过。未进行真实模型及下游实体抽取验证。

目录补建及层级接线后，执行 tests/test_entity_catalog.py 与 tests/test_organization.py，9 项通过。新增测试覆盖中类父 ID 和无效父类。尚未运行真实模型补建和下游实体抽取验收。
