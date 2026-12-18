"""Command-line entry for a saved preprocessing run."""

import argparse
import sys

from identification.identifier import IdentificationConfig
from identification.pipeline import identify_document, load_processed_document
from services.llm_client import LLMError


def main():
    parser = argparse.ArgumentParser(description="从文档预处理产物识别工业本体候选")
    parser.add_argument("processed_run", help="包含第二步五份 JSON 的运行目录")
    parser.add_argument("--resume-from", help="第三步已有识别运行目录")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--repair-retries", type=int, default=1)
    parser.add_argument("--max-chunk-tokens", type=int, default=8000)
    parser.add_argument("--max-request-tokens", type=int, default=32000)
    options = parser.parse_args()
    try:
        config = IdentificationConfig(workers=options.workers, repair_retries=options.repair_retries,
                                      max_chunk_tokens=options.max_chunk_tokens, max_request_tokens=options.max_request_tokens)
        result = identify_document(load_processed_document(options.processed_run), config=config,
                                   resume_from=options.resume_from,
                                   progress=lambda message: print(message, file=sys.stderr, flush=True))
    except (LLMError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(result.output_directory)
    print(result.report.model_dump_json())
    return 0 if result.report.status == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
