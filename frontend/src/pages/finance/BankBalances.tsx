import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, IconButton,
  MenuItem, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Tooltip, Typography,
} from '@mui/material';
import AccountBalanceIcon from '@mui/icons-material/AccountBalance';
import AddIcon from '@mui/icons-material/Add';
import DeleteIcon from '@mui/icons-material/Delete';
import EditIcon from '@mui/icons-material/Edit';
import PrintIcon from '@mui/icons-material/Print';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import dayjs from 'dayjs';
import api from '../../services/api';
import { fetchAccountBalances, fmtBalance } from '../../services/bankLedger';
import type { AccountBalance, LedgerEntry } from '../../services/bankLedger';
import { formatDate } from '../../utils/dateUtils';
import { printReport } from '../../utils/printVoucher';

const REFRESH_MS = 30_000;
const TRANSACTION_TYPES = ['Deposit', 'Withdrawal', 'Transfer', 'Bank Charge'];

const paperSx = { borderRadius: 2, background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.08)' };
const dialogPaperSx = { background: '#1e2235', border: '1px solid rgba(255,255,255,0.12)', borderRadius: 2 };
const inputSx = {
  '& .MuiInputBase-root': { background: 'rgba(255,255,255,0.05)', color: '#e2e8f0' },
  '& label': { color: '#94a3b8' },
  '& .MuiSvgIcon-root': { color: '#94a3b8' },
  '& .MuiFormHelperText-root': { color: '#94a3b8' },
};
const headSx = { '& th': { fontWeight: 700, color: '#94a3b8', borderBottom: '1px solid rgba(255,255,255,0.08)', fontSize: '0.72rem', textTransform: 'uppercase', whiteSpace: 'nowrap' } };
const cellSx = { '& td': { borderBottom: '1px solid rgba(255,255,255,0.05)', color: '#cbd5e1', py: 1 } };
const balanceColor = (v: number | null) => (v == null ? '#94a3b8' : v < 0 ? '#f87171' : '#22c55e');
const accountLabel = (a: AccountBalance) => `${a.bank_name} — ${a.account_name} (${a.account_number})`;
const errorText = (e: any, fallback: string) => (typeof e.response?.data?.detail === 'string' ? e.response.data.detail : fallback);

const today = () => dayjs().format('YYYY-MM-DD');
const newTransaction = () => ({ transaction_type: 'Deposit', transaction_date: today(), amount: '', to_account_id: '', reference: '', description: '' });

const BankBalances: React.FC = () => {
  const [accounts, setAccounts] = useState<AccountBalance[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [entries, setEntries] = useState<LedgerEntry[]>([]);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const [opening, setOpening] = useState<{ account: AccountBalance; amount: string; date: string } | null>(null);
  const [txn, setTxn] = useState<ReturnType<typeof newTransaction> | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LedgerEntry | null>(null);
  const [saving, setSaving] = useState(false);
  const [dialogError, setDialogError] = useState('');

  const selected = accounts.find(a => a.account_id === selectedId) || null;

  const load = useCallback(async () => {
    try {
      const list = await fetchAccountBalances();
      setAccounts(list);
      setSelectedId(id => id || list[0]?.account_id || '');
      setError('');
    } catch (e: any) {
      setError(errorText(e, 'Failed to load bank balances'));
    } finally {
      setLoading(false);
    }
  }, []);

  // Balances follow payments made elsewhere: refresh on a timer and when the user returns to the tab.
  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    window.addEventListener('focus', load);
    return () => { clearInterval(timer); window.removeEventListener('focus', load); };
  }, [load]);

  // `accounts` is a dependency so the statement reloads together with the balances.
  useEffect(() => {
    if (!selectedId) return;
    let current = true;
    api.get(`/bank-ledger/accounts/${selectedId}/statement`, { params: { date_from: from || undefined, date_to: to || undefined } })
      .then(r => { if (current) setEntries(r.data.entries); })
      .catch(e => { if (current) setError(errorText(e, 'Failed to load the statement')); });
    return () => { current = false; };
  }, [selectedId, from, to, accounts]);

  const save = async (request: () => Promise<unknown>, done: string, close: () => void) => {
    setSaving(true);
    setDialogError('');
    try {
      await request();
      close();
      setMessage(done);
      await load();
    } catch (e: any) {
      setDialogError(errorText(e, 'Could not save. Check the values and try again.'));
    } finally {
      setSaving(false);
    }
  };

  const saveOpening = () => {
    if (!opening) return;
    const amount = parseFloat(opening.amount);
    if (Number.isNaN(amount) || !opening.date) return setDialogError('Enter the balance and its date');
    save(() => api.put(`/bank-ledger/accounts/${opening.account.account_id}/opening-balance`, { opening_balance: amount, opening_balance_date: opening.date }),
      'Opening balance saved', () => setOpening(null));
  };

  const saveTransaction = () => {
    if (!txn || !selected) return;
    const amount = parseFloat(txn.amount);
    if (!(amount > 0) || !txn.transaction_date) return setDialogError('Enter a date and an amount greater than 0');
    if (txn.transaction_type === 'Transfer' && !txn.to_account_id) return setDialogError('Select the account to transfer to');
    save(() => api.post('/bank-ledger/transactions', {
      ...txn, amount, bank_account_id: selected.account_id,
      to_account_id: txn.transaction_type === 'Transfer' ? txn.to_account_id : null,
      reference: txn.reference || null, description: txn.description || null,
    }), `${txn.transaction_type} saved`, () => setTxn(null));
  };

  const handlePrint = () => {
    if (!selected) return;
    printReport({
      title: 'Bank Statement',
      subtitle: accountLabel(selected),
      summary: [
        ['Period', `${from ? formatDate(from) : 'Start'} to ${to ? formatDate(to) : formatDate(today())}`],
        ['Current balance', selected.current_balance == null ? 'Opening balance not set' : `${selected.currency} ${fmtBalance(selected.current_balance)}`],
      ],
      sections: [{
        head: ['Date', 'Reference', 'Type', 'Details', 'Balance Before', 'Money In', 'Money Out', 'Balance After'],
        rows: entries.map(e => [formatDate(e.date), e.reference, e.type, e.details, fmtBalance(e.balance_before),
          e.money_in ? fmtBalance(e.money_in) : '', e.money_out ? fmtBalance(e.money_out) : '', fmtBalance(e.balance_after)]),
        money: [4, 5, 6, 7],
      }],
    });
  };

  const openOpening = (account: AccountBalance) => {
    setDialogError('');
    setOpening({ account, amount: account.opening_balance == null ? '' : String(account.opening_balance), date: account.opening_balance_date || today() });
  };

  if (loading) return <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}><CircularProgress /></Box>;

  return (
    <Box sx={{ p: 3 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 3 }}>
        <AccountBalanceIcon sx={{ color: '#10b981', fontSize: 36 }} />
        <Box>
          <Typography variant="h5" sx={{ color: '#e2e8f0', fontWeight: 700 }}>Bank Balances</Typography>
          <Typography variant="body2" sx={{ color: '#94a3b8' }}>Updates automatically after every payment, cleared cheque and transfer</Typography>
        </Box>
      </Box>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {message && <Alert severity="success" sx={{ mb: 2 }} onClose={() => setMessage('')}>{message}</Alert>}

      <TableContainer component={Paper} sx={{ ...paperSx, mb: 3 }}>
        <Table size="small">
          <TableHead>
            <TableRow sx={headSx}>
              <TableCell>Bank account</TableCell>
              <TableCell align="right">Opening balance</TableCell>
              <TableCell align="right">Money in</TableCell>
              <TableCell align="right">Money out</TableCell>
              <TableCell align="right">Current balance</TableCell>
              <TableCell align="right">Cheques not cleared yet</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {accounts.length === 0 && (
              <TableRow><TableCell colSpan={6} align="center" sx={{ color: '#94a3b8', py: 4 }}>No company bank accounts yet. Add one under Company Bank Accounts.</TableCell></TableRow>
            )}
            {accounts.map(a => (
              <TableRow key={a.account_id} hover onClick={() => setSelectedId(a.account_id)}
                sx={{ ...cellSx, cursor: 'pointer', background: a.account_id === selectedId ? 'rgba(16,185,129,0.1)' : undefined }}>
                <TableCell>
                  <Typography variant="body2" sx={{ color: '#e2e8f0', fontWeight: 600 }}>{a.bank_name}</Typography>
                  <Typography variant="caption" sx={{ color: '#94a3b8' }}>{a.account_name} · {a.account_number}</Typography>
                </TableCell>
                <TableCell align="right" sx={{ whiteSpace: 'nowrap' }} onClick={e => e.stopPropagation()}>
                  {a.opening_balance == null ? (
                    <Button size="small" variant="outlined" color="warning" onClick={() => openOpening(a)}>Set opening balance</Button>
                  ) : (
                    <>
                      {fmtBalance(a.opening_balance)}
                      <Tooltip title="Edit opening balance"><IconButton size="small" aria-label="Edit opening balance" onClick={() => openOpening(a)} sx={{ color: '#f59e0b' }}><EditIcon sx={{ fontSize: 16 }} /></IconButton></Tooltip>
                      <Typography variant="caption" sx={{ color: '#94a3b8', display: 'block' }}>{a.opening_balance_date ? formatDate(a.opening_balance_date) : ''}</Typography>
                    </>
                  )}
                </TableCell>
                <TableCell align="right">{fmtBalance(a.money_in)}</TableCell>
                <TableCell align="right">{fmtBalance(a.money_out)}</TableCell>
                <TableCell align="right">
                  {a.current_balance == null
                    ? <Chip size="small" label="Opening balance not set" sx={{ color: '#fbbf24', bgcolor: 'rgba(245,158,11,0.15)' }} />
                    : <Typography sx={{ color: balanceColor(a.current_balance), fontWeight: 800 }}>{a.currency} {fmtBalance(a.current_balance)}</Typography>}
                </TableCell>
                <TableCell align="right">{a.uncleared_deposits ? fmtBalance(a.uncleared_deposits) : '—'}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      {selected && (
        <Paper sx={{ ...paperSx, p: 2 }}>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 2, mb: 2 }}>
            <Box sx={{ flex: 1, minWidth: 240 }}>
              <Typography variant="h6" sx={{ color: '#e2e8f0', fontWeight: 700 }}>{selected.bank_name}</Typography>
              <Typography variant="body2" sx={{ color: '#94a3b8' }}>{selected.account_name} · {selected.account_number}</Typography>
            </Box>
            <DatePicker label="From Date" format="DD/MM/YYYY" value={from ? dayjs(from) : null} onChange={v => setFrom(v?.isValid() ? v.format('YYYY-MM-DD') : '')}
              slotProps={{ field: { clearable: true }, textField: { size: 'small', sx: { ...inputSx, width: 170 } } }} />
            <DatePicker label="To Date" format="DD/MM/YYYY" value={to ? dayjs(to) : null} onChange={v => setTo(v?.isValid() ? v.format('YYYY-MM-DD') : '')}
              slotProps={{ field: { clearable: true }, textField: { size: 'small', sx: { ...inputSx, width: 170 } } }} />
            <Button variant="outlined" startIcon={<PrintIcon />} onClick={handlePrint} disabled={entries.length === 0}>Print</Button>
            <Button variant="contained" color="success" startIcon={<AddIcon />} onClick={() => { setDialogError(''); setTxn(newTransaction()); }}>Add bank entry</Button>
          </Box>
          <TableContainer>
            <Table size="small">
              <TableHead>
                <TableRow sx={headSx}>
                  <TableCell>Date</TableCell>
                  <TableCell>Reference</TableCell>
                  <TableCell>Type</TableCell>
                  <TableCell>Details</TableCell>
                  <TableCell align="right">Balance before</TableCell>
                  <TableCell align="right">Money in</TableCell>
                  <TableCell align="right">Money out</TableCell>
                  <TableCell align="right">Balance after</TableCell>
                  <TableCell />
                </TableRow>
              </TableHead>
              <TableBody>
                {entries.length === 0 && (
                  <TableRow><TableCell colSpan={9} align="center" sx={{ color: '#94a3b8', py: 4 }}>No bank entries for this period.</TableCell></TableRow>
                )}
                {/* Newest first, so the latest payment is at the top. */}
                {[...entries].reverse().map((e, i) => (
                  <TableRow key={`${e.source}-${e.source_id}-${e.type}-${i}`} sx={cellSx}>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>{formatDate(e.date)}</TableCell>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>{e.reference}</TableCell>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>{e.type}</TableCell>
                    <TableCell>{e.details || '—'}</TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{fmtBalance(e.balance_before)}</TableCell>
                    <TableCell align="right" sx={{ color: '#22c55e !important', whiteSpace: 'nowrap' }}>{e.money_in ? `+ ${fmtBalance(e.money_in)}` : ''}</TableCell>
                    <TableCell align="right" sx={{ color: '#f59e0b !important', whiteSpace: 'nowrap' }}>{e.money_out ? `− ${fmtBalance(e.money_out)}` : ''}</TableCell>
                    <TableCell align="right" sx={{ color: `${balanceColor(e.balance_after)} !important`, fontWeight: 700, whiteSpace: 'nowrap' }}>{fmtBalance(e.balance_after)}</TableCell>
                    <TableCell align="center">
                      {e.source === 'manual' && (
                        <Tooltip title="Delete entry"><IconButton size="small" aria-label="Delete entry" onClick={() => { setDialogError(''); setDeleteTarget(e); }} sx={{ color: '#ef4444' }}><DeleteIcon sx={{ fontSize: 17 }} /></IconButton></Tooltip>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </Paper>
      )}

      {/* Opening balance */}
      <Dialog open={!!opening} onClose={() => !saving && setOpening(null)} maxWidth="xs" fullWidth slotProps={{ paper: { sx: dialogPaperSx } }}>
        <DialogTitle sx={{ color: '#e2e8f0', fontWeight: 700 }}>Opening balance</DialogTitle>
        <DialogContent>
          {dialogError && <Alert severity="error" sx={{ mb: 2 }}>{dialogError}</Alert>}
          {opening && (
            <Stack spacing={2} sx={{ mt: 1 }}>
              <Typography variant="body2" sx={{ color: '#94a3b8' }}>{accountLabel(opening.account)}</Typography>
              <TextField autoFocus fullWidth type="number" label={`Balance (${opening.account.currency})`} value={opening.amount} sx={inputSx}
                onChange={e => setOpening({ ...opening, amount: e.target.value })} />
              <DatePicker label="At the start of" format="DD/MM/YYYY" disableFuture value={opening.date ? dayjs(opening.date) : null}
                onChange={v => setOpening({ ...opening, date: v?.isValid() ? v.format('YYYY-MM-DD') : '' })}
                slotProps={{ textField: { fullWidth: true, sx: inputSx, helperText: 'Payments on this day and later change the balance. Earlier ones are already included in it.' } }} />
            </Stack>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setOpening(null)} disabled={saving} sx={{ color: '#94a3b8' }}>Cancel</Button>
          <Button variant="contained" color="success" onClick={saveOpening} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
        </DialogActions>
      </Dialog>

      {/* Bank entry */}
      <Dialog open={!!txn} onClose={() => !saving && setTxn(null)} maxWidth="xs" fullWidth slotProps={{ paper: { sx: dialogPaperSx } }}>
        <DialogTitle sx={{ color: '#e2e8f0', fontWeight: 700 }}>Add bank entry</DialogTitle>
        <DialogContent>
          {dialogError && <Alert severity="error" sx={{ mb: 2 }}>{dialogError}</Alert>}
          {txn && selected && (
            <Stack spacing={2} sx={{ mt: 1 }}>
              <Typography variant="body2" sx={{ color: '#94a3b8' }}>
                {accountLabel(selected)}<br />Payment vouchers and tenant cheques are added automatically. Do not enter them here.
              </Typography>
              <TextField select fullWidth label="Type" value={txn.transaction_type} sx={inputSx} onChange={e => setTxn({ ...txn, transaction_type: e.target.value })}>
                {TRANSACTION_TYPES.map(t => <MenuItem key={t} value={t}>{t}</MenuItem>)}
              </TextField>
              {txn.transaction_type === 'Transfer' && (
                <TextField select fullWidth label="Transfer to" value={txn.to_account_id} sx={inputSx} onChange={e => setTxn({ ...txn, to_account_id: e.target.value })}>
                  {accounts.filter(a => a.account_id !== selected.account_id).map(a => <MenuItem key={a.account_id} value={a.account_id}>{accountLabel(a)}</MenuItem>)}
                </TextField>
              )}
              <DatePicker label="Date" format="DD/MM/YYYY" disableFuture value={txn.transaction_date ? dayjs(txn.transaction_date) : null}
                onChange={v => setTxn({ ...txn, transaction_date: v?.isValid() ? v.format('YYYY-MM-DD') : '' })}
                slotProps={{ textField: { fullWidth: true, sx: inputSx } }} />
              <TextField fullWidth type="number" label={`Amount (${selected.currency})`} value={txn.amount} sx={inputSx} onChange={e => setTxn({ ...txn, amount: e.target.value })} />
              <TextField fullWidth label="Reference" value={txn.reference} sx={inputSx} onChange={e => setTxn({ ...txn, reference: e.target.value })} slotProps={{ htmlInput: { maxLength: 100 } }} />
              <TextField fullWidth label="Description" value={txn.description} sx={inputSx} onChange={e => setTxn({ ...txn, description: e.target.value })} />
            </Stack>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setTxn(null)} disabled={saving} sx={{ color: '#94a3b8' }}>Cancel</Button>
          <Button variant="contained" color="success" onClick={saveTransaction} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
        </DialogActions>
      </Dialog>

      {/* Delete a manual entry */}
      <Dialog open={!!deleteTarget} onClose={() => !saving && setDeleteTarget(null)} slotProps={{ paper: { sx: dialogPaperSx } }}>
        <DialogTitle sx={{ color: '#e2e8f0', fontWeight: 700 }}>Delete bank entry</DialogTitle>
        <DialogContent>
          {dialogError && <Alert severity="error" sx={{ mb: 2 }}>{dialogError}</Alert>}
          {deleteTarget && (
            <Typography sx={{ color: '#94a3b8' }}>
              Delete this {deleteTarget.type.toLowerCase()} of {fmtBalance(deleteTarget.money_in || deleteTarget.money_out)} dated {formatDate(deleteTarget.date)}?
              {deleteTarget.type.startsWith('Transfer') && ' It will be removed from both accounts.'} This cannot be undone.
            </Typography>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setDeleteTarget(null)} disabled={saving} sx={{ color: '#94a3b8' }}>Cancel</Button>
          <Button variant="contained" color="error" disabled={saving}
            onClick={() => deleteTarget && save(() => api.delete(`/bank-ledger/transactions/${deleteTarget.source_id}`), 'Bank entry deleted', () => setDeleteTarget(null))}>
            {saving ? 'Deleting…' : 'Delete'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default BankBalances;
