"""Pydantic schema the AI model fills in via Structured Outputs."""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str
    quantity: float = Field(description="Quantity as printed. Use 1 if not shown.")
    unit_price: float = Field(description="Unit price exactly as printed (inc or ex GST, as the invoice shows it).")
    line_total: float = Field(description="Line amount exactly as printed on the invoice.")
    gst_treatment: Literal["taxable", "gst_free"] = Field(
        description="'gst_free' only if the invoice marks the line GST-free / no GST (e.g. '*', 'GST-free', 'FRE'). Otherwise 'taxable'."
    )


class ExtractedInvoice(BaseModel):
    supplier_name: str
    supplier_abn: Optional[str] = Field(description="ABN exactly as printed, digits and spaces only. null if absent.")
    supplier_email: Optional[str]
    invoice_number: str
    invoice_date: str = Field(description="ISO date YYYY-MM-DD. Australian invoices use DD/MM/YYYY.")
    due_date: Optional[str] = Field(description="ISO date YYYY-MM-DD, or null.")
    is_tax_invoice: bool = Field(description="True if the document is titled 'Tax Invoice'.")
    amounts_include_gst: bool = Field(
        description="True if line amounts are GST-inclusive, False if line amounts are ex-GST and GST is added at the bottom."
    )
    line_items: list[LineItem]
    subtotal: float = Field(description="Subtotal as printed (ex-GST if amounts exclude GST; if only a GST-inclusive total exists, repeat the total).")
    gst_total: float = Field(description="Total GST as printed. 0 if none.")
    total: float = Field(description="Amount payable including GST, as printed.")
    currency: str = Field(description="ISO currency code, usually AUD.")
    confidence: Literal["high", "medium", "low"] = Field(
        description="Your confidence that every field above was read correctly from the document."
    )
    extraction_notes: str = Field(description="Anything unclear, handwritten, cut off, or assumed. Empty string if nothing.")
