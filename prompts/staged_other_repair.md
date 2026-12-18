仅处理 repair_items 中的失败条目，按原 section 和 index 返回 repairs。通过的候选已经保留，不要重新输出。修正后的七要素候选只含 element_type、name、definition、evidence；引文必须逐字来自 current_chunk，并引用 evidence_catalog 中的编号。无法得到原文支持时将 item 设为 null，写明 reason。不得为通过校验而虚构候选、引用或约束。
按同一粒度修正，优先复用 type_catalog 中同要素的名称。具体对象、方法、参数和要求留在引文中。复用对象限于已登记的事件、行动或规则候选。
