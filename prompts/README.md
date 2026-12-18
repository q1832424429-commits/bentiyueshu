# 提示词文件地图

所有模型提示词通过 `services/prompt_loader.py` 读取。下面的顺序是发送给模型的系统消息顺序。各阶段还会发送当前文档、候选、证据和模型输出 Schema 等运行时数据。

| 阶段 | 活跃文件与拼接顺序 |
|---|---|
| 文档全局理解 | `document_understanding.md` → 运行时生成的 `DomainProfile` Schema |
| 文档级七要素类型目录 | `entity_catalog.md` → 目录 JSON Schema |
| 实体候选 | `staged_common.md` → `staged_entities.md` → 条件成立时 `staged_references.md` |
| 属性与关系候选 | `staged_common.md` → `staged_properties_relations.md` → 条件成立时 `staged_references.md` |
| 其余要素与超边候选 | `staged_common.md` → `staged_other_elements.md` → 条件成立时 `staged_references.md` |
| 其余要素逐项补判 | `staged_other_repair.md`，只发送失败条目和当前块证据 |
| 概念与超边消歧（可选精修） | `concept_disambiguation.md` |
| 行动和规则的概念关联补齐（可选精修） | `concept_link_supplement.md` → `LinkProposals` Schema |
| 上位概念归纳（可选精修） | `concept_generalization.md` |
| 专业定义（可选精修） | `ontology_construction.md` |

| 活跃文件 | 唯一职责 |
|---|---|
| `document_understanding.md` | 约束文档整体业务理解的范围和证据。 |
| `entity_catalog.md` | 根据原文样本为七要素建立可复用的类型目录。 |
| `entity_catalog_review.md` | 在可选精修中复核未归类实体。 |
| `staged_common.md` | 给三次候选识别提供共用的证据和范围原则。 |
| `staged_entities.md` | 指定实体类型识别任务。 |
| `staged_properties_relations.md` | 指定属性归属与二元关系识别任务。 |
| `staged_other_elements.md` | 指定状态、事件、行动、规则和超边候选识别任务。 |
| `staged_other_repair.md` | 只补判未通过逐项校验的候选。 |
| `staged_references.md` | 规定已接受候选的引用方式。 |
| `concept_disambiguation.md` | 规定候选对的语义判断类别和依据。 |
| `concept_link_supplement.md` | 依据原文补齐行动和规则到已归并类型的引用。 |
| `concept_generalization.md` | 规定共同上位概念的提案条件。 |
| `ontology_construction.md` | 规定基于证据修订专业概念定义。 |

`staged_references.md` 仅在当前块已有接受的候选时追加。分阶段指令沿用原来的直接拼接方式，相邻文件内容之间不额外插入换行。提示词和响应结构都参与识别检查点的匹配。Instructor 随后按 `schemas/extraction.py` 的响应模型附加格式约束及可能的校验反馈。

`config/seven_elements.yaml`、`config/semantic_boundaries.yaml` 和 `config/hyperedge_spec.yaml` 是语义配置，识别阶段会从中选取适用的边界和原则放入用户消息。

文档理解阶段依据上传文档生成 `ontology_scope`。三次分块识别均收到这个字段和 `user_scope`，优先采用用户指定的范围。全局样本未覆盖的业务仍根据当前块原文判断。候选需要有证据支持的可复用含义，适用范围或语义不清的项目记入 `uncertainties`。

七要素分块识别均优先复用文档目录中的类型。实体、属性、关系的原文细术语放在 `source_terms` 并提供引文，不能放进同义词。关系 `name` 只写谓词，端点另存。第三组七要素候选的模型输出只要求类别、名称、简短定义和原文证据。程序逐项校验并生成内部候选 ID；超边和复用建议作为可选项独立逐项校验。失败项按 section/index 补判，已接受项不回传。56 个实例字段不进入该组抽取 Schema。原有数值规则校验器未更改；轻量规则不自动生成强制限值。

## DEPRECATED

| 文件 | 唯一职责 |
|---|---|
| `deprecated/ontology_identification.md` | 为历史单次识别协议及旧检查点提供业务指令。 |
| `deprecated/ontology_identification_format.md` | 为历史单次识别协议提供精简 JSON 传输格式。 |

旧文件只有 `identification/identifier.py` 的兼容入口读取。加载时去掉文件头部的 DEPRECATED 标记，保持既有检查点使用的原始提示词内容。

请求前向标准错误输出一行 JSON。记录阶段、分块 ID、实际参与的提示词文件、`prompt_chars` 和使用的语义配置文件。`prompt_chars` 是发送给模型的消息内容字符数，包括运行时上下文和 Instructor 追加的格式说明。没有分块的阶段用 `null` 表示 `chunk_id`。
