import { createSlice, type PayloadAction } from '@reduxjs/toolkit';

export type LookMode = 'classic' | 'house';

export const LOOK_STORAGE_KEY = 'booth_look';

/** Read the persisted UI look, defaulting to `classic`. */
export function readStoredLook(): LookMode {
  try {
    return localStorage.getItem(LOOK_STORAGE_KEY) === 'house' ? 'house' : 'classic';
  } catch {
    return 'classic';
  }
}

/** Toggle `html.house` when signed in (`active`) and persist the user's choice. */
export function applyLook(look: LookMode, active: boolean, persist = true): void {
  if (typeof document !== 'undefined' && document.documentElement?.classList) {
    document.documentElement.classList.toggle('house', active && look === 'house');
  }
  if (!persist) return;
  try {
    localStorage.setItem(LOOK_STORAGE_KEY, look);
  } catch {
    // ignore storage errors
  }
}

interface LookState {
  mode: LookMode;
}

const initialState: LookState = {
  mode: readStoredLook(),
};

const lookSlice = createSlice({
  name: 'look',
  initialState,
  reducers: {
    setLook(state, action: PayloadAction<LookMode>) {
      state.mode = action.payload;
    },
    toggleLook(state) {
      state.mode = state.mode === 'house' ? 'classic' : 'house';
    },
  },
});

export const { setLook, toggleLook } = lookSlice.actions;
export default lookSlice.reducer;
