"""The shape every extraction must have, whichever model produced it. Numbers stay strings here (verbatim
from the document); they are parsed to Decimal in code, never by the model."""
from __future__ import annotations
from typing import Optional
from pydantic import BaseModel, Field


class InvLine(BaseModel):
    item_code: Optional[str] = Field(None, description="Printed item code / UPC, or null if the invoice prints none")
    description: str
    cases: Optional[str] = Field(None, description="Quantity as printed (cases, or units when the pack column says EA)")
    units_per_case: Optional[str] = Field(None, description="Units in one case. 1 when the pack column says EA. N for 'N/CS'.")
    pack_raw: Optional[str] = Field(None, description="The pack column exactly as printed, e.g. 'EA' or '6/CS'")
    case_cost: str = Field(description="Price of one case (or one unit when units_per_case is 1), as printed")
    line_total: str = Field(description="Line amount exactly as printed, even if it looks wrong")
    handwritten_note: Optional[str] = Field(None, description="Any handwritten correction or note on this line, verbatim")


class InvFee(BaseModel):
    name: str
    amount: str = Field(description="Signed amount as printed. Charges positive, allowances/discounts negative.")


class InvoiceIn(BaseModel):
    supplier: str
    invoice_no: str
    date: str = Field(description="Invoice date as ISO yyyy-mm-dd. Dates on these invoices are MM/DD/YYYY.")
    terms: Optional[str] = None
    bill_to: Optional[str] = Field(None, description="The Bill To / Ship To store name as printed")
    lines: list[InvLine]
    fees: list[InvFee] = []
    discounts: list[InvFee] = []
    printed_subtotal: Optional[str] = None
    printed_total: str = Field(description="TOTAL DUE exactly as printed")


# JSON schema handed to the model providers (tool input schema / response schema)
JSON_SCHEMA = InvoiceIn.model_json_schema()

PROMPT = """Extract this supplier invoice into the record_invoice schema.
Rules:
- Copy every number exactly as printed. Do NOT calculate, correct or round anything. If a total looks wrong, still copy it.
- Dates on these invoices are MM/DD/YYYY: output ISO yyyy-mm-dd.
- Column meaning differs by supplier. Normalise to cases / units_per_case / case_cost:
  * columns Cases, Units/Cs, Case Cost: copy them.
  * pack column 'EA': units_per_case = 1, cases = the quantity, case_cost = the unit price.
  * pack column 'N/CS' (for example 6/CS): units_per_case = N and the printed unit price is the price of one case.
  * a description like '6pk (4/cs)' means 4 units per case.
- Fees (delivery, container deposit) go in fees with a positive amount. Allowances and discounts go in discounts with a negative amount.
- If something is struck through or handwritten, put the handwritten value in cases/handwritten_note and keep the printed line_total as printed.
- Use null for anything not printed, for example item_code on invoices that print none. Never invent values."""
