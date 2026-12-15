from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field


class OpeningBalanceUpdate(BaseModel):
    opening_balance: Decimal = Field(..., max_digits=16, decimal_places=2)
    opening_balance_date: date


class BankTransactionCreate(BaseModel):
    bank_account_id: str
    to_account_id: Optional[str] = None      # Transfer only
    transaction_type: Literal["Deposit", "Withdrawal", "Transfer", "Bank Charge"]
    transaction_date: date
    amount: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2)
    reference: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = None
