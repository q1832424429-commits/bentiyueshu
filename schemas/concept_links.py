"""Evidence-backed links between canonical ontology concepts."""

from typing import Literal

from schemas.candidate import CandidateEvidence, Derivation
from schemas.common import DataModel, Identifier, KnowledgeReference, SevenElement, VerificationStatus


SupplementLinkType = Literal[
    "action_executor", "action_target", "action_tool", "rule_applies_to",
    "rule_condition", "rule_conclusion", "rule_constrains_attribute",
]
ConceptLinkType = Literal[
    "attribute_owner", "relation_source", "relation_target", "state_owner", "event_participant",
    SupplementLinkType,
]

KNOWLEDGE_TYPES = {kind.value for kind in SevenElement}
LINK_ENDPOINTS = {
    "attribute_owner": ("Attribute", KNOWLEDGE_TYPES - {"Attribute"}),
    "relation_source": ("Relation", KNOWLEDGE_TYPES),
    "relation_target": ("Relation", KNOWLEDGE_TYPES),
    "state_owner": ("State", {"Entity", "Action", "Event"}),
    "event_participant": ("Event", KNOWLEDGE_TYPES),
    "action_executor": ("Action", {"Entity"}),
    "action_target": ("Action", {"Entity", "Action", "Event"}),
    "action_tool": ("Action", {"Entity"}),
    "rule_applies_to": ("Rule", KNOWLEDGE_TYPES - {"Rule"}),
    "rule_condition": ("Rule", KNOWLEDGE_TYPES - {"Rule"}),
    "rule_conclusion": ("Rule", {"Attribute", "Relation", "State", "Action", "Event"}),
    "rule_constrains_attribute": ("Rule", {"Attribute"}),
}


class ConceptLink(DataModel):
    source_ref: KnowledgeReference
    target_ref: KnowledgeReference
    link_type: ConceptLinkType
    role: Identifier | None = None
    scope: Identifier
    evidence: CandidateEvidence
    derivation_type: Derivation
    review_status: VerificationStatus = VerificationStatus.PENDING

    def validate_endpoints(self, concepts):
        source_type, target_types = LINK_ENDPOINTS[self.link_type]
        if self.source_ref.root not in concepts or self.target_ref.root not in concepts:
            raise ValueError("关联端点未注册")
        if concepts[self.source_ref.root] != source_type or concepts[self.target_ref.root] not in target_types:
            raise ValueError(f"{self.link_type} 的关联端点类别不匹配")
