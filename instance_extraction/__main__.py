import argparse

from instance_extraction.config import load_project_llm_config
from instance_extraction.pipeline import extract_document

parser = argparse.ArgumentParser(description="依据本体抽取文档知识实例")
parser.add_argument("document")
parser.add_argument("ontology_ir")
parser.add_argument("--output", default="outputs/instance-extraction")
args = parser.parse_args()
load_project_llm_config()
print(extract_document(args.document, args.ontology_ir, output_root=args.output))
