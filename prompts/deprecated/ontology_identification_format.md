<!-- DEPRECATED: 历史识别路径与检查点续跑使用。 -->
## JSON Schema 对应的精简传输格式

每个原文片段在 current_chunk 中以 [E1] 等编号标记。evidence_catalog 中的表格单元格另有原文。证据只写 {"ref":"E1","quote":"逐字原文"}，区间、文档 ID 和块 ID 由程序补齐。当前块中的标记本身不是原文。补充上下文不能作为证据。

给当前块的候选分配唯一的短 ID。所有候选引用，包括 parent_concepts、owner_types、applies_to、条件里的 object，都填写已返回的候选 ID（如 "c1"）。缺少对应候选时省略该引用，或用 unresolved_references 保留有原文依据的名称及预期角色。模型归纳写在定义或 Claim 中，引用仍然使用原文。审核状态通常省略，允许 pending、missing、conflict。

返回一个 JSON 对象，包含 ontology_candidates、semantic_links、hyperedge_candidates、unresolved_references、uncertainties 五个数组。允许空数组，uncertainties 只接受字符串。出现复用时可增加 reuse_candidates。各字段用英文键，名称、定义和理由保持文档语言。优先返回原文支撑、可复用的核心类型。同一段的近义、重复或只在本次出现的内容不要拆成多个候选。定义和理由各用一句，证据引用能支持判断的最短原文。仅填写有业务意义、证据支持的可选字段。

候选示例：{"candidate_id":"c1","element_type":"Entity","name":"水泵","definition":"输送液体的设备类型","identification_basis":"文中作为一类设备描述","derivation_type":"explicit","evidence":[{"ref":"E1","quote":"水泵用于输送液体"}]}

可选 aliases 是 Claim 数组。semantic_details 是对象，kind 由 element_type 推导。下面列出的各类型字段必须写在 semantic_details 对象里，例如 {"semantic_details":{"parent_concepts":[...]}}。按类型和实际证据填写：

- Entity：parent_concepts[]、object_type、business_scope、representative_objects[]。
- Attribute：owner_types[]、datatype、units[]、value_semantics[]、conditions[]、representative_values[]。
- Relation：relation_semantics、source_concepts[]、target_concepts[]、direction、conditions[]。
- State：dimension、owner_types[]、state_values[]、transitions[]（from_state、to_state、可选 triggers[]）。
- Event：event_type、participants[]（Claim 的值含 role 和 concept_ref）、triggers[]、possible_impacts[]、occurrence_semantics（observed、hypothetical、predicted、type_definition、planned）。
- Action：action_type、executor_types[]、target_types[]、operation、methods[]、parameters[]（Claim 的值含 name，可有 attribute_ref 和 observed_value）、preconditions[]、expected_results[]。
- Rule：rule_type、applies_to[]、business_scope、conditions[]、conclusion_or_requirement、constraint_nature（mandatory、recommended、permitted、prohibited、inference）、exceptions[]。

除示例和 transitions 外，上述语义字段是 Claim。[] 表示数组。每条已知 Claim 都提供 value、derivation_type、assertion_kind、evidence。derivation_type 只用 explicit 或 inferred。assertion_kind 只用 fact、design、plan、hypothesis、requirement，或 {"status":"unknown"}。两个字段含义不同。示例含 kind（individual、value、illustration）、description、assertion_kind、evidence 和可选 value，且仅在帮助理解类型时提供。数值对象含 value、datatype、可选 unit 和 value_semantics。结构化条件含 object、property、operator、value。条件组含 operator（AND、OR、NOT）和 conditions。无法安全形式化的条件使用 {"status":"pending_formalization","text":"原文条件"}。

引用类 Claim 的 value 直接填候选 ID，例如 {"value":"c1","derivation_type":"explicit","assertion_kind":"fact","evidence":[{"ref":"E1","quote":"泵体"}]}。参与角色是对象形式，例如 value 为 {"role":"执行者","concept_ref":"c1"}。条件无法确定数据类型或运算符时，直接返回待形式化的原文条件。

semantic_links 每项含 source_ref、target_ref、link_type、derivation_type、evidence，可选 role。link_type 可用 subclass_of、synonym_of、attribute_owner、relation_source、relation_target、state_owner、event_participant、action_executor、action_target、rule_applies_to、rule_condition、rule_conclusion。unresolved_references 每项含 original_name、expected_role、reason、evidence，可选 source_ref。reuse_candidates 每项含 concept_ref、reason、derivation_type、evidence。

超边候选含 candidate_id、name、definition、derivation_type、evidence、participant_candidates、construction_basis，可选 parameter_candidates、condition_candidates、observed_example。参与者含 participant_id、role_name、role_semantics、concept_ref、derivation_type、evidence。参数含 name、derivation_type、evidence，可选 attribute_ref、owner_role、owner_participant_id、observed_value。提供 owner_participant_id 时同时提供对应的 owner_role。construction_basis 含 joint_business_semantics、binary_decomposition_loses_meaning（true）、lost_meaning、existing_node_sufficient（false）、existing_node_assessment。condition_candidates 是 Claim 数组。

如果输入有 repair_items，只返回需要修复的条目，例如 {"repairs":[{"section":"ontology_candidates","index":0,"item":{...}}]}。index 是输入指定的行号。保留已有候选 ID，可引用 retained_candidates 中的 ID。能保留候选时修复或删除有问题的可选字段。如果整个条目没有证据支持，可以返回 item 为 null，并用 reason 说明原因。不要复写正常条目。
