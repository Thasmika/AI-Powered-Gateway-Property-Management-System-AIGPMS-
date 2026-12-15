import React, { useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField } from '@mui/material';
import api from '../services/api';
import { useAuth } from '../context/AuthContext';

const EMPTY = { current: '', next: '', confirm: '' };
const inputSx = { '& .MuiInputBase-root': { background: 'rgba(255,255,255,0.05)', color: '#e2e8f0' }, '& label, & .MuiFormHelperText-root': { color: '#94a3b8' } };

const ChangePasswordDialog: React.FC<{ open: boolean; onClose: () => void }> = ({ open, onClose }) => {
  const { replaceToken } = useAuth();
  const [form, setForm] = useState(EMPTY);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState(false);

  const close = () => { setForm(EMPTY); setError(''); setDone(false); onClose(); };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (form.next !== form.confirm) return setError('The two new passwords are not the same.');
    setSaving(true);
    setError('');
    try {
      const { data } = await api.post('/auth/change-password', { current_password: form.current, new_password: form.next });
      replaceToken(data.access_token);
      setForm(EMPTY);
      setDone(true);
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Could not change the password. Please try again.');
    } finally {
      setSaving(false);
    }
  };

  const field = (key: keyof typeof EMPTY, label: string, autoComplete: string, helperText?: string) => (
    <TextField fullWidth required type="password" label={label} autoComplete={autoComplete} helperText={helperText} sx={inputSx}
      value={form[key]} onChange={e => setForm({ ...form, [key]: e.target.value })} />
  );

  return (
    <Dialog open={open} onClose={() => !saving && close()} maxWidth="xs" fullWidth
      slotProps={{ paper: { sx: { background: '#1e2235', border: '1px solid rgba(255,255,255,0.12)', borderRadius: 2 } } }}>
      <form onSubmit={submit}>
        <DialogTitle sx={{ color: '#e2e8f0', fontWeight: 700 }}>Change password</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            {error && <Alert severity="error">{error}</Alert>}
            {done ? (
              <Alert severity="success">Password changed. Any other device using this account has been signed out.</Alert>
            ) : (
              <>
                {field('current', 'Current password', 'current-password')}
                {field('next', 'New password', 'new-password', 'At least 10 characters')}
                {field('confirm', 'New password again', 'new-password')}
              </>
            )}
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={close} disabled={saving} sx={{ color: '#94a3b8' }}>{done ? 'Close' : 'Cancel'}</Button>
          {!done && <Button type="submit" variant="contained" disabled={saving}>{saving ? 'Saving…' : 'Change password'}</Button>}
        </DialogActions>
      </form>
    </Dialog>
  );
};

export default ChangePasswordDialog;
