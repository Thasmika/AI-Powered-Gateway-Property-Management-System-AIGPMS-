import api from './api';

export interface AccountBalance {
  account_id: string; account_name: string; bank_name: string; account_number: string; currency: string;
  opening_balance: number | null; opening_balance_date: string | null;
  money_in: number; money_out: number; uncleared_deposits: number;
  /** null = opening balance not set yet, so the balance is unknown. */
  current_balance: number | null;
}

export interface LedgerEntry {
  date: string; source: string; source_id: string; reference: string; type: string; details: string;
  money_in: number; money_out: number; balance_before: number | null; balance_after: number | null;
}

export type VoucherBalances = Record<string, { before: number; after: number }>;

export const fmtBalance = (v: number | null | undefined) =>
  v == null ? '—' : v.toLocaleString('en-AE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const fetchAccountBalances = async (): Promise<AccountBalance[]> => (await api.get('/bank-ledger/balances')).data;

/** Balances are an extra on voucher screens: if they cannot be read, the vouchers still show. */
export const fetchVoucherBalances = async (): Promise<VoucherBalances> => {
  try {
    return (await api.get('/bank-ledger/voucher-balances')).data;
  } catch {
    return {};
  }
};

export const withBalances = (vouchers: any[], balances: VoucherBalances): any[] => vouchers.map(v => ({
  ...v,
  balance_before: balances[v.voucher_id]?.before ?? null,
  balance_after: balances[v.voucher_id]?.after ?? null,
}));

/** Sentence added to the "saved" message so the new balance is visible straight away. */
export const voucherBalanceText = async (voucherId: string): Promise<string> => {
  const b = (await fetchVoucherBalances())[voucherId];
  return b ? ` — bank balance: AED ${fmtBalance(b.before)} → AED ${fmtBalance(b.after)}` : '';
};

/** Bank balance before and after a tenant cheque was cleared or returned. */
export const chequeBalanceText = async (accountId: string | null, reference: string, action: 'clear' | 'return'): Promise<string> => {
  if (!accountId) return '';
  try {
    const { entries } = (await api.get(`/bank-ledger/accounts/${accountId}/statement`)).data as { entries: LedgerEntry[] };
    const source = action === 'clear' ? 'pdc_received' : 'cheque_return';
    const mine = entries.filter(e => e.source === source && e.reference === reference && e.balance_before != null);
    return mine.length
      ? `Bank balance: AED ${fmtBalance(mine[0].balance_before)} → AED ${fmtBalance(mine[mine.length - 1].balance_after)}`
      : '';
  } catch {
    return '';
  }
};
