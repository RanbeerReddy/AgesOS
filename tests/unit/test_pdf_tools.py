"""Unit tests for native_pdf_read and native_pdf_edit tools."""

from __future__ import annotations

import json
from pathlib import Path

import fitz
import pytest

from aegisos.security.policy import ExecutionContext, PolicyEngine
from aegisos.tools.builtin import create_default_registry


@pytest.mark.asyncio
async def test_native_pdf_read_and_edit(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Original Draft Title", fontsize=14)
    doc.save(str(pdf_path))
    doc.close()

    policy = PolicyEngine(
        permissions={
            "1": {
                "native_pdf_read": "ALLOW",
                "native_pdf_edit": "ALLOW",
            }
        }
    )
    reg = create_default_registry(policy_engine=policy, include_native=True)
    ctx = ExecutionContext(agent_id=1, execution_id=1)

    read_out = json.loads(
        await reg.execute_tool("native_pdf_read", {"path": str(pdf_path)}, ctx)
    )
    assert read_out["page_count"] == 1
    assert "Original Draft Title" in read_out["pages"][0]["text"]

    # Replace text and save in-place
    edit_out = json.loads(
        await reg.execute_tool(
            "native_pdf_edit",
            {
                "path": str(pdf_path),
                "action": "replace_text",
                "search_text": "Original Draft Title",
                "text": "Final Paper Title",
            },
            ctx,
        )
    )
    assert edit_out["saved"] is True

    # Add footer text
    await reg.execute_tool(
        "native_pdf_edit",
        {
            "path": str(pdf_path),
            "action": "add_text",
            "page": 1,
            "x": 72,
            "y": 750,
            "text": "Reviewed by AgesOS",
        },
        ctx,
    )

    read_after = json.loads(
        await reg.execute_tool("native_pdf_read", {"path": str(pdf_path)}, ctx)
    )
    text_after = read_after["pages"][0]["text"]
    assert "Final Paper Title" in text_after
    assert "Reviewed by AgesOS" in text_after
