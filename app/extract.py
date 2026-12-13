"""PDF -> ExtractedInvoice using an LLM with structured outputs."""
import base64
import json
from pathlib import Path

from . import config
from .schema import ExtractedInvoice

PROMPT = """You are reading an Australian supplier invoice (a bill we must pay).
Extract the fields exactly as printed. Do not correct arithmetic, do not fix the ABN,
and do not invent values: if something is missing use null and say so in extraction_notes.
Dates on Australian invoices are DD/MM/YYYY; return them as YYYY-MM-DD."""


def extract(pdf_path: Path) -> ExtractedInvoice:
    if config.MOCK_CLAUDE:
        return _mock(pdf_path)
    if config.LLM_PROVIDER == "anthropic":
        return _anthropic(pdf_path)
    return _openai(pdf_path)


def _openai(pdf_path: Path) -> ExtractedInvoice:
    from openai import OpenAI

    if not config.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY missing from .env")
    client = OpenAI(api_key=config.OPENAI_API_KEY)
    pdf_b64 = base64.standard_b64encode(pdf_path.read_bytes()).decode()
    resp = client.responses.parse(
        model=config.OPENAI_MODEL,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_file", "filename": pdf_path.name,
                 "file_data": f"data:application/pdf;base64,{pdf_b64}"},
                {"type": "input_text", "text": PROMPT},
            ],
        }],
        text_format=ExtractedInvoice,
    )
    if resp.output_parsed is None:
        raise RuntimeError(f"OpenAI returned no structured output (status={resp.status})")
    return resp.output_parsed


def _anthropic(pdf_path: Path) -> ExtractedInvoice:
    import anthropic

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    pdf_b64 = base64.standard_b64encode(pdf_path.read_bytes()).decode()
    resp = client.messages.parse(
        model=config.CLAUDE_MODEL,
        max_tokens=4096,
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_b64}},
            {"type": "text", "text": PROMPT},
        ]}],
        output_format=ExtractedInvoice,
    )
    if resp.parsed_output is None:
        raise RuntimeError(f"Claude returned no structured output (stop_reason={resp.stop_reason})")
    return resp.parsed_output


def _mock(pdf_path: Path) -> ExtractedInvoice:
    sidecar = pdf_path.with_suffix(".expected.json")
    if not sidecar.exists():
        meta = pdf_path.with_suffix(".meta.json")
        if meta.exists():
            orig = json.loads(meta.read_text()).get("original_name", "")
            sidecar = config.ROOT / "samples" / Path(orig).with_suffix(".expected.json").name
    if not sidecar.exists():
        raise RuntimeError("Mock extraction only works with the generated sample PDFs")
    return ExtractedInvoice.model_validate_json(sidecar.read_text())
