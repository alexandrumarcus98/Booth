import { createAsyncThunk, createSlice, type PayloadAction } from '@reduxjs/toolkit';
import { logoutThunk } from '@/app/authSlice';
import { ApiError, apiFetch } from '@/lib/api';
import {
  normalizeWebAuthnError,
  prepareCreationOptions,
  prepareRequestOptions,
  serializeAuthenticationCredential,
  serializeRegistrationCredential,
} from '@/lib/passkeys';
import {
  parseWithSchema,
  passkeyOptionsResponseSchema,
  vaultStatusResponseSchema,
} from '@/lib/schemas';
import type { VaultStatusResponse } from '@/types/api';

interface VaultState {
  unlocked: boolean;
  expiresIn: number;
  sessionEpoch: number;
  generation: number;
  playbackSafe: boolean;
  maintenanceSafe: boolean;
  activitySafe: boolean;
}

interface EpochVaultResult {
  status: VaultStatusResponse | null;
  epoch: number;
}

const initialState: VaultState = {
  unlocked: false,
  expiresIn: 0,
  sessionEpoch: 0,
  generation: 0,
  playbackSafe: true,
  maintenanceSafe: true,
  activitySafe: true,
};

function applyUnlockedState(state: VaultState, nextUnlocked: boolean, expiresIn?: number) {
  if (state.unlocked !== nextUnlocked) {
    state.generation += 1;
    state.playbackSafe = false;
    state.maintenanceSafe = false;
    state.activitySafe = false;
  }
  state.unlocked = nextUnlocked;
  if (expiresIn !== undefined) {
    state.expiresIn = nextUnlocked ? Math.max(0, expiresIn) : 0;
  } else if (!nextUnlocked) {
    state.expiresIn = 0;
  }
}

function readSessionEpoch(getState: () => unknown): number {
  return (getState() as { vault?: VaultState }).vault?.sessionEpoch ?? 0;
}

export const syncVaultStatusThunk = createAsyncThunk<EpochVaultResult, AbortSignal | undefined>(
  'vault/syncStatus',
  async (signal, { getState }) => {
    const epoch = readSessionEpoch(getState);
    try {
      const raw = await apiFetch<unknown>('/api/vault/status', { signal });
      const status: VaultStatusResponse = parseWithSchema(
        vaultStatusResponseSchema,
        raw,
        'Unexpected Vault status response.',
      );
      return { status, epoch };
    } catch {
      return { status: null, epoch };
    }
  },
);

export const unlockVaultPinThunk = createAsyncThunk<
  EpochVaultResult,
  string,
  { rejectValue: string }
>('vault/unlockPin', async (pin, { getState, rejectWithValue }) => {
  const epoch = readSessionEpoch(getState);
  try {
    const rawUnlock = await apiFetch<unknown>('/api/vault/unlock', {
      method: 'POST',
      body: JSON.stringify({ pin }),
    });
    const unlockRes: VaultStatusResponse = parseWithSchema(
      vaultStatusResponseSchema,
      rawUnlock,
      'Unexpected Vault unlock response.',
    );
    const status: VaultStatusResponse = await apiFetch<unknown>('/api/vault/status')
      .then((raw) => parseWithSchema(vaultStatusResponseSchema, raw, 'Unexpected Vault status response.'))
      .catch(() => unlockRes);
    return { status, epoch };
  } catch (err) {
    return rejectWithValue(
      err instanceof ApiError || err instanceof Error ? err.message : 'Unable to unlock Vault.',
    );
  }
});

export const unlockVaultPasskeyThunk = createAsyncThunk<
  EpochVaultResult,
  void,
  { rejectValue: string }
>('vault/unlockPasskey', async (_, { getState, rejectWithValue }) => {
  const epoch = readSessionEpoch(getState);
  try {
    const rawStart = await apiFetch<unknown>('/api/vault/unlock/passkey/options', {
      method: 'POST',
    });
    const start = parseWithSchema(
      passkeyOptionsResponseSchema,
      rawStart,
      'Unexpected passkey unlock options response.',
    );
    const credential = (await navigator.credentials.get({
      publicKey: prepareRequestOptions(start.options),
    })) as PublicKeyCredential | null;
    if (!credential) {
      return rejectWithValue('Passkey prompt was cancelled.');
    }
    const rawVerify = await apiFetch<unknown>('/api/vault/unlock/passkey/verify', {
      method: 'POST',
      body: JSON.stringify({
        challenge_id: start.challenge_id,
        credential: serializeAuthenticationCredential(credential),
      }),
    });
    const verifyRes: VaultStatusResponse = parseWithSchema(
      vaultStatusResponseSchema,
      rawVerify,
      'Unexpected passkey unlock verification response.',
    );
    const status: VaultStatusResponse = await apiFetch<unknown>('/api/vault/status')
      .then((raw) => parseWithSchema(vaultStatusResponseSchema, raw, 'Unexpected Vault status response.'))
      .catch(() => verifyRes);
    return { status, epoch };
  } catch (err) {
    return rejectWithValue(
      err instanceof ApiError ? err.message : normalizeWebAuthnError(err),
    );
  }
});

export const lockVaultThunk = createAsyncThunk<void, void, { rejectValue: string }>(
  'vault/lock',
  async (_, { rejectWithValue }) => {
    try {
      await apiFetch('/api/vault/lock', { method: 'POST' });
    } catch (err) {
      return rejectWithValue(
        err instanceof ApiError || err instanceof Error ? err.message : 'Could not lock vault.',
      );
    }
  },
);

export const registerPasskeyThunk = createAsyncThunk<
  void,
  string | undefined,
  { rejectValue: string }
>('vault/registerPasskey', async (deviceName, { rejectWithValue }) => {
  try {
    const rawStart = await apiFetch<unknown>('/api/auth/passkeys/register/options', {
      method: 'POST',
    });
    const start = parseWithSchema(
      passkeyOptionsResponseSchema,
      rawStart,
      'Unexpected passkey registration options response.',
    );
    const credential = (await navigator.credentials.create({
      publicKey: prepareCreationOptions(start.options),
    })) as PublicKeyCredential | null;
    if (!credential) {
      return rejectWithValue('Passkey registration was cancelled.');
    }
    await apiFetch('/api/auth/passkeys/register/verify', {
      method: 'POST',
      body: JSON.stringify({
        challenge_id: start.challenge_id,
        device_name: deviceName?.trim() || 'Passkey',
        credential: serializeRegistrationCredential(credential),
      }),
    });
  } catch (err) {
    return rejectWithValue(
      err instanceof ApiError ? err.message : normalizeWebAuthnError(err),
    );
  }
});

const vaultSlice = createSlice({
  name: 'vault',
  initialState,
  reducers: {
    setVaultState(state, action: PayloadAction<{ unlocked: boolean; expiresIn?: number }>) {
      applyUnlockedState(state, action.payload.unlocked, action.payload.expiresIn);
    },
    tickVaultCountdown(state) {
      if (!state.unlocked || state.expiresIn <= 0) return;
      if (state.expiresIn <= 1) {
        applyUnlockedState(state, false, 0);
      } else {
        state.expiresIn -= 1;
      }
    },
    ensureVaultExpiry(state, action: PayloadAction<number>) {
      if (state.unlocked && state.expiresIn <= 0 && action.payload > 0) {
        state.expiresIn = action.payload;
      }
    },
    markPlaybackSafe(state, action: PayloadAction<number>) {
      if (!state.unlocked && state.generation === action.payload) {
        state.playbackSafe = true;
      }
    },
    markMaintenanceSafe(state, action: PayloadAction<number>) {
      if (!state.unlocked && state.generation === action.payload) {
        state.maintenanceSafe = true;
      }
    },
    markActivitySafe(state, action: PayloadAction<number>) {
      if (!state.unlocked && state.generation === action.payload) {
        state.activitySafe = true;
      }
    },
    resetVaultState(state) {
      state.unlocked = false;
      state.expiresIn = 0;
      state.sessionEpoch += 1;
      state.generation += 1;
      state.playbackSafe = true;
      state.maintenanceSafe = true;
      state.activitySafe = true;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(logoutThunk.pending, (state) => {
        state.unlocked = false;
        state.expiresIn = 0;
        state.sessionEpoch += 1;
        state.generation += 1;
        state.playbackSafe = true;
        state.maintenanceSafe = true;
        state.activitySafe = true;
      })
      .addCase(syncVaultStatusThunk.fulfilled, (state, action) => {
        if (action.payload.epoch !== state.sessionEpoch || !action.payload.status) return;
        const nextUnlocked = Boolean(action.payload.status.unlocked);
        applyUnlockedState(
          state,
          nextUnlocked,
          nextUnlocked ? action.payload.status.expires_in_seconds || 0 : 0,
        );
      })
      .addCase(unlockVaultPinThunk.fulfilled, (state, action) => {
        if (action.payload.epoch !== state.sessionEpoch || !action.payload.status) return;
        const nextUnlocked = Boolean(action.payload.status.unlocked);
        applyUnlockedState(
          state,
          nextUnlocked,
          nextUnlocked ? action.payload.status.expires_in_seconds || 0 : 0,
        );
      })
      .addCase(unlockVaultPasskeyThunk.fulfilled, (state, action) => {
        if (action.payload.epoch !== state.sessionEpoch || !action.payload.status) return;
        const nextUnlocked = Boolean(action.payload.status.unlocked);
        applyUnlockedState(
          state,
          nextUnlocked,
          nextUnlocked ? action.payload.status.expires_in_seconds || 0 : 0,
        );
      })
      .addCase(lockVaultThunk.fulfilled, (state) => {
        applyUnlockedState(state, false, 0);
      });
  },
});

export const {
  setVaultState,
  tickVaultCountdown,
  ensureVaultExpiry,
  markPlaybackSafe,
  markMaintenanceSafe,
  markActivitySafe,
  resetVaultState,
} = vaultSlice.actions;
export default vaultSlice.reducer;
