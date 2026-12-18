"""Load the type ontology and the seven-element record specification."""
from pathlib import Path

from schemas.ontology_ir import OntologyIR
from services.specification_loader import SpecificationLoader


def load_context(path):
    ir = OntologyIR.model_validate_json(Path(path).read_bytes())
    spec = SpecificationLoader().load_seven_elements()
    concepts = [item.model_dump(mode="json") for item in ir.all_concepts() if not item.deferred_by_catalog]
    return ir, spec, concepts
