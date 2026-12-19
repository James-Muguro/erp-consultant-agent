from __future__ import annotations

import re

from src.tools.document_generator import generated_document_filename


def test_generated_document_names_are_descriptive_safe_and_unique():
    first = generated_document_filename(
        "Business Requirements Specification",
        "Northwind / ERP: Finance?",
    )
    second = generated_document_filename(
        "Business Requirements Specification",
        "Northwind / ERP: Finance?",
    )

    assert first.startswith("business-requirements-specification_northwind-erp-finance_v")
    assert first.endswith(".docx")
    assert first != second
    assert re.fullmatch(r"[a-z0-9_-]+\.docx", first)


def test_generated_document_name_validates_extension():
    try:
        generated_document_filename("report", "project", "../docx")
    except ValueError as exc:
        assert "extension" in str(exc)
    else:
        raise AssertionError("Unsafe extension was accepted.")
